#!/usr/bin/env python3
"""
Phone Lookup Backend
Handles reverse phone lookups and public directory scraping where possible.

Usage:
  1. (Optional) Get a free Scrape.do token: https://scrape.do (1000 credits/month)
  2. Set environment variable: export SCRAPEDO_TOKEN=your_token
  3. Run: python backend.py
  4. Open phone-lookup.html and it will call this backend automatically

The backend tries:
  - Free APIs (CallTracer, USACallerLookup, FreeCNAM)
  - Scrape.do for TruePeopleSearch / USPhoneBook if a token is provided
"""

import os
import re
import json
import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from bs4 import BeautifulSoup
from urllib.parse import quote
import os

app = Flask(__name__)
CORS(app)

SCRAPEDO_TOKEN = os.environ.get("SCRAPEDO_TOKEN", "")
VERIPHONE_KEY = os.environ.get("VERIPHONE_KEY", "")
LATITUDE_KEY = os.environ.get("LATITUDE_KEY", "")
SCRAPEDO_URL = "https://api.scrape.do/"

# Serve the HTML file from the same folder
@app.route("/")
def index():
    return send_from_directory(os.path.dirname(__file__), "phone-lookup.html")

def scrape_do_fetch(target_url, geo="us", super_proxy=True):
    """Fetch a page via Scrape.do (bypasses Cloudflare + geo blocks)."""
    if not SCRAPEDO_TOKEN:
        return None
    params = {
        "token": SCRAPEDO_TOKEN,
        "url": target_url,
        "geoCode": geo,
    }
    if super_proxy:
        params["super"] = "true"
    try:
        r = requests.get(SCRAPEDO_URL, params=params, timeout=30)
        if r.status_code == 200:
            return r.text
        print(f"Scrape.do status {r.status_code} for {target_url}")
    except Exception as e:
        print(f"Scrape.do error: {e}")
    return None

def parse_truepeoplesearch(html):
    """Extract name/address from TruePeopleSearch HTML (JSON-LD or page text)."""
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    result = {"source": "TruePeopleSearch", "name": None, "address": None, "age": None, "relatives": []}

    # Try JSON-LD ProfilePage
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string)
            if isinstance(data, dict) and data.get("@type") == "ProfilePage":
                main = data.get("mainEntity", {})
                result["name"] = main.get("name")
                addr = main.get("address", {})
                if isinstance(addr, dict):
                    result["address"] = addr.get("streetAddress") or addr.get("addressLocality")
                result["age"] = main.get("age") or main.get("birthDate")
        except:
            pass

    # Fallback: look for common text patterns
    text = soup.get_text(" ", strip=True)
    if not result["name"]:
        m = re.search(r"([A-Z][a-z]+ [A-Z][a-z]+(?: [A-Z][a-z]+)?)\s+(?:Age|years)", text)
        if m:
            result["name"] = m.group(1)

    return result if result["name"] else None

def parse_usphonebook(html):
    """Extract owner info from USPhoneBook reverse phone page."""
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    result = {"source": "USPhoneBook", "name": None, "address": None, "carrier": None}

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string)
            if isinstance(data, dict) and data.get("@type") == "Person":
                result["name"] = data.get("name")
        except:
            pass

    text = soup.get_text(" ", strip=True)
    m = re.search(r"Current Owner[:\s]+([A-Za-z ]+)", text, re.I)
    if m:
        result["name"] = m.group(1).strip()

    return result if result["name"] else None

def search_engine_snippets(engine, query):
    """Generic search via Scrape.do for Google, DuckDuckGo, or Bing."""
    if not SCRAPEDO_TOKEN:
        return []
    if engine == "google":
        url = f"https://www.google.com/search?q={quote(query)}&num=10"
        selectors = "div.g, div[data-hveid], div.tF2Cxc"
        title_sel = "h3"
        snippet_sel = "div.VwiC3b, span.aCOpRe, div[data-sncf]"
    elif engine == "duckduckgo":
        url = f"https://html.duckduckgo.com/html/?q={quote(query)}"
        selectors = "div.result, div.links_main"
        title_sel = "a.result__a"
        snippet_sel = "a.result__snippet"
    elif engine == "bing":
        url = f"https://www.bing.com/search?q={quote(query)}&count=10"
        selectors = "li.b_algo"
        title_sel = "h2"
        snippet_sel = "p"
    else:
        return []

    html = scrape_do_fetch(url, geo="us", super_proxy=True)
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    snippets = []
    for div in soup.select(selectors)[:10]:
        title_el = div.select_one(title_sel)
        snippet_el = div.select_one(snippet_sel)
        if title_el:
            title = title_el.get_text(strip=True)
            snippet = snippet_el.get_text(strip=True) if snippet_el else ""
            link_el = div.select_one("a")
            link = link_el.get("href") if link_el else ""
            if title and len(title) > 5:
                snippets.append({
                    "title": title[:140],
                    "snippet": snippet[:220],
                    "link": link,
                    "engine": engine
                })
    return snippets

def scrape_tellows(digits):
    """Scrape Tellows page for user comments and tags."""
    if not SCRAPEDO_TOKEN:
        return None
    url = f"https://www.tellows.com/num/{digits}"
    html = scrape_do_fetch(url)
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    # Extract score and comments if present
    score_m = re.search(r"Score[:\s]+(\d+)", text, re.I)
    comments = []
    for c in soup.select(".comment, .review, div.comment-body")[:5]:
        ct = c.get_text(strip=True)
        if ct and len(ct) > 10:
            comments.append(ct[:180])
    return {
        "score": score_m.group(1) if score_m else None,
        "comments": comments
    }

@app.route("/lookup", methods=["GET", "POST"])
def lookup():
    data = request.get_json(silent=True) or request.args
    number = data.get("number", "").strip()
    if not number:
        return jsonify({"error": "number required"}), 400

    digits = re.sub(r"\D", "", number)
    if len(digits) < 10:
        return jsonify({"error": "invalid number"}), 400

    # Normalize to 10-digit US for people search sites
    national = digits[-10:]
    e164 = "+" + digits if not digits.startswith("1") else "+" + digits

    results = {
        "number": e164,
        "sources": [],
        "name": None,
        "address": None,
        "carrier": None,
        "location": None,
        "cnam": None,
        "spam": None,
        "notes": [],
        "search_results": [],
        "tellows": None,
        "whatsapp_name": None
    }

    # 1. Free APIs (always try)
    try:
        # CallTracer
        r = requests.get(f"https://calltracer.io/api/lookup/{digits}", timeout=8)
        if r.ok:
            ct = r.json()
            results["sources"].append("CallTracer")
            results["carrier"] = ct.get("carrier") or results["carrier"]
            results["location"] = ct.get("location") or results["location"]
            results["spam"] = ct.get("reports", {})
            if ct.get("timezones"):
                results["timezone"] = ct["timezones"][0]
    except Exception as e:
        results["notes"].append(f"CallTracer failed: {e}")

    try:
        # libphonenumberapi (extra carrier/geo)
        r = requests.get(f"https://libphonenumberapi.com/api/phone-numbers/%2B{digits}", timeout=6)
        if r.ok:
            lib = r.json()
            results["sources"].append("libphonenumberapi")
            results["carrier"] = lib.get("carrier") or results["carrier"]
            results["location"] = lib.get("geo_name") or results["location"]
            results["timezone"] = lib.get("timezone") or results.get("timezone")
    except:
        pass

    try:
        # FreeCNAM
        r = requests.get(f"https://freecnam.org/dip?q={digits}", timeout=6)
        if r.ok and r.text and len(r.text.strip()) < 40 and "error" not in r.text.lower():
            results["cnam"] = r.text.strip()
            results["sources"].append("FreeCNAM")
    except:
        pass

    # Veriphone (international carrier + line type)
    if VERIPHONE_KEY:
        try:
            r = requests.get(
                f"https://api.veriphone.io/v2/verify?phone={e164}&key={VERIPHONE_KEY}",
                timeout=8
            )
            if r.ok:
                vp = r.json()
                results["sources"].append("Veriphone")
                results["carrier"] = vp.get("carrier") or results["carrier"]
                results["location"] = vp.get("phone_region") or results["location"]
                if vp.get("phone_type"):
                    results["notes"].append(f"Veriphone type: {vp['phone_type']}")
        except Exception as e:
            results["notes"].append(f"Veriphone failed: {e}")

    # Latitude 235 (strong for African numbers)
    if LATITUDE_KEY:
        try:
            r = requests.get(
                f"https://api.latitude235.co.za/v1/validate/phone?number={e164}",
                headers={"x-api-key": LATITUDE_KEY},
                timeout=8
            )
            if r.ok:
                lat = r.json()
                results["sources"].append("Latitude235")
                results["carrier"] = lat.get("carrier") or results["carrier"]
                results["location"] = lat.get("country") or results["location"]
                if lat.get("type"):
                    results["notes"].append(f"Latitude type: {lat['type']}")
        except Exception as e:
            results["notes"].append(f"Latitude235 failed: {e}")

    # 2. People search sites via Scrape.do (if token present)
    if SCRAPEDO_TOKEN:
        try:
            # TruePeopleSearch reverse phone
            tps_url = f"https://www.truepeoplesearch.com/resultphone?phoneno={national}"
            html = scrape_do_fetch(tps_url)
            parsed = parse_truepeoplesearch(html)
            if parsed and parsed.get("name"):
                results["name"] = parsed["name"]
                results["address"] = parsed.get("address")
                results["sources"].append("TruePeopleSearch")
                results["notes"].append("Name from TruePeopleSearch (public records)")
        except Exception as e:
            results["notes"].append(f"TruePeopleSearch error: {e}")

        try:
            # USPhoneBook reverse phone
            if not results["name"]:
                formatted = f"{national[:3]}-{national[3:6]}-{national[6:]}"
                upb_url = f"https://www.usphonebook.com/{formatted}"
                html = scrape_do_fetch(upb_url, super_proxy=False)
                parsed = parse_usphonebook(html)
                if parsed and parsed.get("name"):
                    results["name"] = parsed["name"]
                    results["address"] = parsed.get("address")
                    results["sources"].append("USPhoneBook")
        except Exception as e:
            results["notes"].append(f"USPhoneBook error: {e}")
    else:
        results["notes"].append(
            "No SCRAPEDO_TOKEN set. Full name/address lookup requires a free token from https://scrape.do "
            "(1000 credits/month). Set the env var and restart the backend."
        )

    # 3. Multi-engine search for number variations + business-focused queries
    if SCRAPEDO_TOKEN:
        variations = [e164, digits, national]
        # Prefer national format with spaces for ZA landlines (e.g. 012 480 6400)
        if e164.startswith("+27") and len(national) == 10:
            spaced = f"{national[:3]} {national[3:6]} {national[6:]}"
            variations.append(spaced)
            variations.append(national)

        base_query = " OR ".join(f'"{v}"' for v in variations if v)

        all_snippets = []
        # Primary searches
        for engine in ["google", "duckduckgo", "bing"]:
            snips = search_engine_snippets(engine, base_query)
            all_snippets.extend(snips)

        # Business / contact focused queries (these find company pages)
        for extra in [
            f'{base_query} contact OR company OR business OR office',
            f'{base_query} "tel" OR "phone" OR "contact us"',
            f'{base_query} site:co.za OR site:com'
        ]:
            snips = search_engine_snippets("google", extra)
            all_snippets.extend(snips[:4])

        # Deduplicate and filter lookup sites
        seen = set()
        unique = []
        junk_keywords = [
            "reverse phone", "who called", "phone lookup", "caller id",
            "whitepages", "spokeo", "truecaller", "robokiller", "spydialer",
            "truepeoplesearch", "fastpeoplesearch", "usphonebook", "tellows",
            "directory 411", "whocalled", "free reverse", "lookup tool",
            "spam check", "who is calling"
        ]
        for s in all_snippets:
            title_lower = s["title"].lower()
            snippet_lower = (s.get("snippet") or "").lower()
            combined = title_lower + " " + snippet_lower
            if any(k in combined for k in junk_keywords):
                continue
            key = s["title"][:70].lower()
            if key not in seen and len(s["title"]) > 6:
                seen.add(key)
                unique.append(s)

        results["search_results"] = unique[:12]
        if unique:
            results["sources"].append("Google/DuckDuckGo/Bing")
            results["notes"].append(f"Found {len(unique)} public results")
            # Try to extract a likely company/name from the top result title
            if not results["name"] and unique:
                for s in unique[:3]:
                    top = s["title"]
                    clean = top.split(" - ")[0].split("|")[0].split("–")[0].strip()
                    # Prefer titles that look like business names
                    if (10 < len(clean) < 70 and 
                        not any(x in clean.lower() for x in ["search", "lookup", "phone", "who called", "directory", "google"])):
                        results["name"] = clean
                        results["notes"].append(f"Name extracted from search: {clean}")
                        break
                if not results["name"]:
                    # Last resort: take first clean-looking title
                    clean = unique[0]["title"].split(" - ")[0].split("|")[0].strip()
                    if len(clean) > 5:
                        results["name"] = clean
                        results["notes"].append("Name taken from first search title")
        else:
            # Fallback: return some results even if filtered, so user sees something
            if all_snippets:
                results["search_results"] = all_snippets[:6]
                results["notes"].append("Showing unfiltered results (lookup sites may appear)")
            else:
                results["notes"].append("No search results returned from engines")

        # Try Reverse South Africa for ZA numbers
        if e164.startswith("+27"):
            try:
                rsa_url = f"https://www.reversesouthafrica.com/lookup/{national}/"
                html = scrape_do_fetch(rsa_url)
                if html:
                    soup = BeautifulSoup(html, "html.parser")
                    # Look for name-like text
                    text = soup.get_text(" ", strip=True)
                    name_m = re.search(r"(?:Name|Owner|Caller)[:\s]+([A-Z][a-z]+(?: [A-Z][a-z]+)+)", text)
                    if name_m and not results["name"]:
                        results["name"] = name_m.group(1)
                        results["sources"].append("ReverseSouthAfrica")
                        results["notes"].append("Name from Reverse South Africa")
            except Exception as e:
                results["notes"].append(f"RSA scrape error: {e}")
        if tellows:
            results["tellows"] = tellows
            results["sources"].append("Tellows")
            results["notes"].append("Tellows spam/comments scraped")

        # Tellows
        tellows = scrape_tellows(digits)
        if tellows:
            results["tellows"] = tellows
            results["sources"].append("Tellows")
            results["notes"].append("Tellows spam/comments scraped")

        # Simple WhatsApp Business check (public profile page)
        wa_url = f"https://wa.me/{digits}"
        wa_html = scrape_do_fetch(wa_url)
        if wa_html and "business" in wa_html.lower():
            soup = BeautifulSoup(wa_html, "html.parser")
            name_el = soup.select_one("title, h1, .business-name")
            if name_el:
                results["whatsapp_name"] = name_el.get_text(strip=True)[:80]
                results["sources"].append("WhatsApp")
                results["notes"].append("Possible WhatsApp Business name found")

    # Fallback message
    if not results["name"] and not results["cnam"] and not results["search_results"]:
        results["notes"].append(
            "No public name found in free sources. Try the directory links in the frontend, "
            "or add a Scrape.do token for automated TruePeopleSearch/USPhoneBook lookups."
        )

    return jsonify(results)

@app.route("/health")
def health():
    return jsonify({
        "status": "ok",
        "scrapedo_configured": bool(SCRAPEDO_TOKEN),
        "veriphone_configured": bool(VERIPHONE_KEY),
        "latitude_configured": bool(LATITUDE_KEY),
        "message": "Set SCRAPEDO_TOKEN, VERIPHONE_KEY and LATITUDE_KEY env vars for full lookups"
    })

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"Starting Phone Lookup Backend on port {port}")
    print(f"Scrape.do token: {'SET' if SCRAPEDO_TOKEN else 'NOT SET (limited mode)'}")
    app.run(host="0.0.0.0", port=port, debug=False)
