import os,re
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup
from flask import Flask,request,jsonify,send_from_directory
import phonenumbers
from phonenumbers import carrier,geocoder,timezone
app=Flask(__name__)
KEYS={k:os.getenv(k,'') for k in ('BRAVE_SEARCH_API_KEY','VERIPHONE_KEY','LATITUDE_KEY','SCRAPEDO_TOKEN')}
@app.get('/')
def index():return send_from_directory(os.path.dirname(os.path.abspath(__file__)),'phone-lookup.html')
@app.get('/health')
def health():return jsonify(status='ok',configured={k:bool(v) for k,v in KEYS.items()})
def digits(s):return re.sub(r'\D','',str(s or ''))
def exact(text,number):
    d=digits(number)
    return bool(d and re.search(r'(?<!\d)'+r'[\s().-]*'.join(map(re.escape,d))+r'(?!\d)',text or ''))
def api(name,url,params,headers,number):
    try:
        r=requests.get(url,params=params,headers=headers,timeout=9);r.raise_for_status();v=r.json()
        if not isinstance(v,dict):raise ValueError()
        returned=v.get('e164') or v.get('international_number') or v.get('phone') or v.get('number')
        if returned and digits(returned)!=digits(number):return dict(source=name,status='mismatch')
        if name=='Veriphone' and v.get('status')=='success':
            return dict(source=name,status='ok',valid=v.get('phone_valid'),carrier=v.get('carrier'),type=v.get('phone_type'),region=v.get('phone_region'))
        if name=='Latitude235' and 'valid' in v:
            return dict(source=name,status='ok',valid=v.get('valid'),carrier=v.get('carrier'),type=v.get('type'),region=v.get('country'))
        return dict(source=name,status='no usable data')
    except (requests.RequestException,ValueError):return dict(source=name,status='unavailable')
def search(number,local):
    if not KEYS['BRAVE_SEARCH_API_KEY']:return [],'Brave Search API key not configured. Manual search links remain available.'
    q=' OR '.join('"'+x+'"' for x in dict.fromkeys((number,local,digits(number))))
    try:
        r=requests.get('https://api.search.brave.com/res/v1/web/search',params={'q':q,'count':10},headers={'X-Subscription-Token':KEYS['BRAVE_SEARCH_API_KEY'],'Accept':'application/json'},timeout=12)
        r.raise_for_status();raw=r.json().get('web',{}).get('results',[])
    except (requests.RequestException,ValueError):return [],'Search provider unavailable.'
    found=[];seen=set()
    for x in raw:
        url=x.get('url','');p=urlparse(url)
        if p.scheme!='https' or not p.hostname or p.username or p.password:continue
        if url in seen:continue
        title=BeautifulSoup(x.get('title',''),'html.parser').get_text(' ',strip=True)[:180]
        snippet=BeautifulSoup(x.get('description',''),'html.parser').get_text(' ',strip=True)[:500]
        if not (exact(title+' '+snippet,number) or exact(title+' '+snippet,local)):continue
        seen.add(url);found.append(dict(title=title,snippet=snippet,url=url,source=p.hostname,verification='Exact number in indexed snippet only'))
    if KEYS['SCRAPEDO_TOKEN']:
        count=0
        for x in found:
            host=urlparse(x['url']).hostname or ''
            if count>=3:break
            if not any(host==t or host.endswith('.'+t) for t in ('co.za','org.za','gov.za','ac.za')):continue
            count+=1
            try:
                r=requests.get('https://api.scrape.do/',params={'token':KEYS['SCRAPEDO_TOKEN'],'url':x['url']},timeout=12);r.raise_for_status()
                text=BeautifulSoup(r.text[:300000],'html.parser').get_text(' ',strip=True)
                x['verification']='Exact number confirmed on public page' if exact(text,number) or exact(text,local) else 'Page fetched but exact number not confirmed'
            except requests.RequestException:x['verification']='Page verification unavailable'
    return found,'Public mentions are not proof of ownership.'
@app.get('/lookup')
def lookup():
    raw=request.args.get('number','').strip();region=request.args.get('region','ZA').upper()
    if not re.fullmatch(r'[+\d\s().-]{5,64}',raw) or not re.fullmatch('[A-Z]{2}',region):return jsonify(error='Enter a valid number and country.'),400
    try:n=phonenumbers.parse(raw,region)
    except phonenumbers.NumberParseException:return jsonify(error='Number cannot be parsed.'),400
    if not phonenumbers.is_possible_number(n):return jsonify(error='Impossible phone number.'),400
    e164=phonenumbers.format_number(n,phonenumbers.PhoneNumberFormat.E164)
    local=phonenumbers.format_number(n,phonenumbers.PhoneNumberFormat.NATIONAL)
    valid=phonenumbers.is_valid_number(n)
    info=dict(e164=e164,national=local,international=phonenumbers.format_number(n,phonenumbers.PhoneNumberFormat.INTERNATIONAL),country=phonenumbers.region_code_for_number(n),valid=valid,type=str(phonenumbers.number_type(n)),original_carrier=carrier.name_for_number(n,'en'),numbering_area=geocoder.description_for_number(n,'en'),timezones=list(timezone.time_zones_for_number(n)))
    checks=[dict(source='libphonenumber',status='ok',valid=valid,carrier=info['original_carrier'],region=info['numbering_area'])]
    if valid and KEYS['VERIPHONE_KEY']:checks.append(api('Veriphone','https://api.veriphone.io/v2/verify',{'phone':e164},{'Authorization':'Bearer '+KEYS['VERIPHONE_KEY']},e164))
    if valid and KEYS['LATITUDE_KEY'] and info['country'] in {'ZA','NG','KE','GH','TZ','UG','ZM','ZW','BW','NA','MZ','MW','RW','ET','EG','MA','TN','DZ','SN','CI','CM','AO','CD','MU','LS','SZ'}:
        checks.append(api('Latitude235','https://api.latitude235.co.za/v1/validate/phone',{'number':e164},{'x-api-key':KEYS['LATITUDE_KEY']},e164))
    mentions,note=search(e164,local) if valid else ([], 'Invalid numbering format; search skipped.')
    return jsonify(number=info,checks=checks,mentions=mentions,note=note)
if __name__=='__main__':app.run(host='0.0.0.0',port=int(os.getenv('PORT','5000')))
