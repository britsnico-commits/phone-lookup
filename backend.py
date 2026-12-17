#!/usr/bin/env python3

"""
PUBLIC PHONE LOOKUP
===================

Public telephone-number validation and web mention search.

Features:
- International phone-number normalization
- South African search targeting
- Multiple complete-number search formats
- Brave Search API integration
- Additional search-result snippets
- Public business-page verification
- Scrape.do integration
- Veriphone integration
- Latitude235 integration
- Source deduplication
- Exact telephone-number matching
- Provider error reporting
- No automatic private-person identity inference

Required packages:
    flask
    requests
    beautifulsoup4
    phonenumbers
    gunicorn

Environment variables:
    BRAVE_SEARCH_API_KEY
    SCRAPEDO_TOKEN
    VERIPHONE_KEY
    LATITUDE_KEY

Render start command:
    gunicorn backend:app
"""

import os
import re
import ipaddress
import logging

from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import phonenumbers

from bs4 import BeautifulSoup

from phonenumbers import (
    carrier,
    geocoder,
    timezone,
    PhoneNumberType
)

from flask import (
    Flask,
    request,
    jsonify,
    send_from_directory
)


# ============================================================
# CONFIGURATION
# ============================================================

app = Flask(__name__)

logging.basicConfig(level=logging.INFO)

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(
    os.path.abspath(__file__)
)

BRAVE_KEY = os.environ.get(
    "BRAVE_SEARCH_API_KEY", ""
).strip()

SCRAPEDO_TOKEN = os.environ.get(
    "SCRAPEDO_TOKEN", ""
).strip()

VERIPHONE_KEY = os.environ.get(
    "VERIPHONE_KEY", ""
).strip()

LATITUDE_KEY = os.environ.get(
    "LATITUDE_KEY", ""
).strip()

DEFAULT_REGION = "ZA"

REQUEST_TIMEOUT = 10

MAX_SEARCH_RESULTS = 20

MAX_PAGE_CHECKS = 8

MAX_PAGE_BYTES = 500000

BRAVE_URL = (
    "https://api.search.brave.com/res/v1/web/search"
)

SCRAPEDO_URL = "https://api.scrape.do/"

VERIPHONE_URL = (
    "https://api.veriphone.io/v2/verify"
)

LATITUDE_URL = (
    "https://api.latitude235.co.za/v1/validate/phone"
)

USER_AGENT = (
    "PublicPhoneLookup/3.0 "
    "(public business contact verification)"
)


# ============================================================
# ALLOWED BUSINESS WEBSITE DOMAINS
# ============================================================

# These domains may be checked for publicly listed
# business telephone numbers.
#
# This is not permission to bypass access restrictions.
# Only publicly accessible pages should be processed.

ALLOWED_BUSINESS_DOMAINS = (
    "worldorgs.com",
    "africabz.com",
    "pretoria.co.za",
    "thinklocal.co.za",
    "ivote.co.za",
    "infobel.co.za",
    "infobelpro.com",
    "co.za",
    "org.za",
    "gov.za",
    "ac.za"
)


# ============================================================
# BASIC ROUTES
# ============================================================

@app.route("/")
def index():

    return send_from_directory(
        BASE_DIR,
        "phone-lookup.html"
    )


@app.route("/health")
def health():

    return jsonify({

        "status": "ok",

        "version": "3.0",

        "configured": {

            "BRAVE_SEARCH_API_KEY": bool(BRAVE_KEY),

            "SCRAPEDO_TOKEN": bool(SCRAPEDO_TOKEN),

            "VERIPHONE_KEY": bool(VERIPHONE_KEY),

            "LATITUDE_KEY": bool(LATITUDE_KEY)

        }

    })


# ============================================================
# NUMBER NORMALIZATION
# ============================================================

def digits_only(value):

    return re.sub(
        r"\D",
        "",
        str(value or "")
    )


def normalize_number(raw, region="ZA"):

    if not isinstance(raw, str):

        raise ValueError(
            "Phone number must be text."
        )

    raw = raw.strip()

    if not re.fullmatch(
        r"[+\d\s().-]{5,64}",
        raw
    ):

        raise ValueError(
            "Invalid phone-number characters."
        )

    try:

        parsed = phonenumbers.parse(
            raw,
            region
        )

    except phonenumbers.NumberParseException:

        raise ValueError(
            "Could not parse the telephone number."
        )

    if not phonenumbers.is_possible_number(parsed):

        raise ValueError(
            "Number is not possible under its numbering plan."
        )

    e164 = phonenumbers.format_number(
        parsed,
        phonenumbers.PhoneNumberFormat.E164
    )

    national = phonenumbers.format_number(
        parsed,
        phonenumbers.PhoneNumberFormat.NATIONAL
    )

    international = phonenumbers.format_number(
        parsed,
        phonenumbers.PhoneNumberFormat.INTERNATIONAL
    )

    country = (
        phonenumbers.region_code_for_number(parsed)
        or region
    )

    number_type = phonenumbers.number_type(
        parsed
    )

    type_names = {

        PhoneNumberType.FIXED_LINE:
            "Fixed line",

        PhoneNumberType.MOBILE:
            "Mobile",

        PhoneNumberType.FIXED_LINE_OR_MOBILE:
            "Fixed line or mobile",

        PhoneNumberType.VOIP:
            "VoIP",

        PhoneNumberType.TOLL_FREE:
            "Toll free",

        PhoneNumberType.PREMIUM_RATE:
            "Premium rate",

        PhoneNumberType.SHARED_COST:
            "Shared cost",

        PhoneNumberType.PERSONAL_NUMBER:
            "Personal number",

        PhoneNumberType.PAGER:
            "Pager"

    }

    return {

        "e164": e164,

        "national": national,

        "international": international,

        "country": country,

        "valid": phonenumbers.is_valid_number(
            parsed
        ),

        "type": type_names.get(
            number_type,
            "Unknown"
        ),

        "original_carrier": (
            carrier.name_for_number(
                parsed,
                "en"
            ) or None
        ),

        "numbering_area": (
            geocoder.description_for_number(
                parsed,
                "en"
            ) or None
        ),

        "timezones": list(
            timezone.time_zones_for_number(
                parsed
            )
        )

    }


# ============================================================
# NUMBER VARIATIONS
# ============================================================

def generate_variations(info):

    """
    Generate complete-number representations.

    Never use partial-number searches as evidence
    of a match.
    """

    e164 = info["e164"]

    national = info["national"]

    international = info["international"]

    variations = [
        e164,
        national,
        international,
        digits_only(e164),
        digits_only(national)
    ]

    if info["country"] == "ZA":

        local_digits = digits_only(national)

        if len(local_digits) == 10:

            variations.extend([

                local_digits[:3]
                + " "
                + local_digits[3:6]
                + " "
                + local_digits[6:],

                local_digits[:3]
                + "-"
                + local_digits[3:6]
                + "-"
                + local_digits[6:],

                "+27 "
                + local_digits[1:3]
                + " "
                + local_digits[3:6]
                + " "
                + local_digits[6:]

            ])

    return list(
        dict.fromkeys(
            value.strip()
            for value in variations
            if value and value.strip()
        )
    )


# ============================================================
# EXACT NUMBER MATCHING
# ============================================================

def exact_number_match(text, variations):

    """
    Match complete telephone numbers.

    Allows spaces, brackets, periods and dashes
    between digits.

    Does not accept a shorter digit substring
    inside a longer telephone number.
    """

    if not text:

        return False

    for variation in variations:

        digits = digits_only(variation)

        if len(digits) < 7:

            continue

        pattern = (
            r"(?<!\d)"
            + r"[\s().-]*".join(
                map(re.escape, digits)
            )
            + r"(?!\d)"
        )

        if re.search(
            pattern,
            text
        ):

            return True

    return False


# ============================================================
# SAFE BUSINESS URL CHECKING
# ============================================================

def allowed_business_url(url):

    try:

        parsed = urlparse(url)

        if parsed.scheme != "https":

            return False

        if not parsed.hostname:

            return False

        if parsed.username or parsed.password:

            return False

        hostname = parsed.hostname.lower()

        if hostname == "localhost":

            return False

        try:

            ipaddress.ip_address(hostname)

            return False

        except ValueError:

            pass

        return any(

            hostname == domain
            or hostname.endswith("." + domain)

            for domain in ALLOWED_BUSINESS_DOMAINS

        )

    except (ValueError, TypeError):

        return False


# ============================================================
# BRAVE SEARCH
# ============================================================

def brave_search(query, country="ZA"):

    if not BRAVE_KEY:

        return [], "not_configured"

    headers = {

        "Accept": "application/json",

        "X-Subscription-Token": BRAVE_KEY

    }

    params = {

        "q": query,

        "count": 20,

        "country": (
            country
            if country in ("ZA", "US", "GB", "AU", "CA")
            else "ALL"
        ),

        "search_lang": "en",

        "extra_snippets": "true",

        "safesearch": "moderate"

    }

    try:

        response = requests.get(

            BRAVE_URL,

            headers=headers,

            params=params,

            timeout=REQUEST_TIMEOUT

        )

        response.raise_for_status()

        data = response.json()

        results = data.get(
            "web", {}
        ).get(
            "results", []
        )

        return results, "ok"

    except requests.HTTPError as error:

        status = (
            error.response.status_code
            if error.response is not None
            else "unknown"
        )

        logger.warning(
            "Brave HTTP error: %s",
            status
        )

        return [], f"http_{status}"

    except (
        requests.RequestException,
        ValueError
    ):

        logger.warning(
            "Brave search unavailable."
        )

        return [], "unavailable"


# ============================================================
# PUBLIC PAGE RETRIEVAL
# ============================================================

def fetch_public_page(url):

    """
    Retrieve permitted public business pages.

    Scrape.do is used when configured.

    The application does not access private
    social-media accounts or bypass authentication.
    """

    if not allowed_business_url(url):

        return None

    try:

        if SCRAPEDO_TOKEN:

            response = requests.get(

                SCRAPEDO_URL,

                params={

                    "token": SCRAPEDO_TOKEN,

                    "url": url

                },

                timeout=15

            )

        else:

            response = requests.get(

                url,

                headers={
                    "User-Agent": USER_AGENT
                },

                timeout=REQUEST_TIMEOUT,

                allow_redirects=False

            )

        response.raise_for_status()

        content_type = response.headers.get(
            "Content-Type", ""
        ).lower()

        if (
            content_type
            and "html" not in content_type
            and "text/plain" not in content_type
        ):

            return None

        html = response.text[:MAX_PAGE_BYTES]

        soup = BeautifulSoup(
            html,
            "html.parser"
        )

        for element in soup([
            "script",
            "style",
            "noscript"
        ]):

            element.decompose()

        return soup.get_text(
            " ",
            strip=True
        )

    except requests.RequestException:

        return None


# ============================================================
# SEARCH RESULT NORMALIZATION
# ============================================================

def clean_text(value):

    if not value:

        return ""

    soup = BeautifulSoup(
        str(value),
        "html.parser"
    )

    return soup.get_text(
        " ",
        strip=True
    )


def normalize_search_result(item):

    url = item.get(
        "url", ""
    )

    parsed = urlparse(url)

    if (
        parsed.scheme != "https"
        or not parsed.hostname
    ):

        return None

    title = clean_text(
        item.get("title", "")
    )[:180]

    description = clean_text(
        item.get("description", "")
    )[:500]

    extra_snippets = item.get(
        "extra_snippets", []
    )

    if not isinstance(
        extra_snippets,
        list
    ):

        extra_snippets = []

    extra_text = " ".join(

        clean_text(value)

        for value in extra_snippets

    )[:1000]

    return {

        "title": title,

        "snippet": description,

        "extra_text": extra_text,

        "url": url,

        "source": parsed.hostname,

        "verification": "Unverified",

        "match_type": None

    }


# ============================================================
# SEARCH PUBLIC NUMBER MENTIONS
# ============================================================

def search_public_mentions(info):

    variations = generate_variations(info)

    # Separate queries improve coverage compared with
    # one large OR query.

    queries = []

    for variation in variations[:5]:

        queries.append(
            f'"{variation}"'
        )

    # Prioritise common South African business formats.

    if info["country"] == "ZA":

        queries.extend([

            f'"{info["national"]}" South Africa',

            f'"{info["e164"]}" business',

            f'"{info["national"]}" Pretoria'

        ])

    all_results = []

    provider_statuses = []

    for query in dict.fromkeys(queries):

        results, status = brave_search(
            query,
            info["country"]
        )

        provider_statuses.append(status)

        all_results.extend(results)

    # Deduplicate by URL.

    candidates = []

    seen = set()

    for item in all_results:

        result = normalize_search_result(
            item
        )

        if not result:

            continue

        url = result["url"]

        if url in seen:

            continue

        seen.add(url)

        candidates.append(result)

    verified = []

    page_candidates = []

    for result in candidates:

        combined_text = " ".join([

            result["title"],

            result["snippet"],

            result["extra_text"]

        ])

        if exact_number_match(
            combined_text,
            variations
        ):

            result["verification"] = (
                "Exact telephone number found "
                "in indexed search text"
            )

            result["match_type"] = (
                "indexed_exact_match"
            )

            verified.append(result)

        elif allowed_business_url(
            result["url"]
        ):

            page_candidates.append(result)

    # Check business pages even when the search snippet
    # does not display the number.

    page_candidates = page_candidates[
        :MAX_PAGE_CHECKS
    ]

    def verify_candidate(result):

        page_text = fetch_public_page(
            result["url"]
        )

        if not page_text:

            return None

        if exact_number_match(
            page_text,
            variations
        ):

            result["verification"] = (
                "Exact telephone number confirmed "
                "in publicly accessible page text"
            )

            result["match_type"] = (
                "page_verified"
            )

            return result

        return None

    if page_candidates:

        with ThreadPoolExecutor(
            max_workers=4
        ) as executor:

            futures = [

                executor.submit(
                    verify_candidate,
                    result
                )

                for result in page_candidates

            ]

            for future in as_completed(
                futures
            ):

                try:

                    result = future.result()

                    if result:

                        verified.append(result)

                except Exception:

                    logger.warning(
                        "Public page verification failed."
                    )

    # Remove duplicate URLs.

    unique = []

    seen_urls = set()

    for result in verified:

        url = result["url"]

        if url in seen_urls:

            continue

        seen_urls.add(url)

        unique.append(result)

    # Prefer actual page verification.

    unique.sort(

        key=lambda item:

            0 if item["match_type"] == "page_verified"
            else 1

    )

    if not BRAVE_KEY:

        note = (
            "Brave Search API is not configured."
        )

    elif all(
        status != "ok"
        for status in provider_statuses
    ):

        note = (
            "The public search provider did not "
            "return a successful response."
        )

    elif unique:

        note = (
            f"Found {len(unique)} public web mentions "
            "containing the complete telephone number. "
            "These results do not prove current ownership."
        )

    else:

        note = (
            "No verified exact-number mentions were "
            "returned. This does not mean the number "
            "is absent from Google or other public indexes."
        )

    # Remove internal-only fields.

    output = []

    for result in unique[:MAX_SEARCH_RESULTS]:

        output.append({

            "title": result["title"],

            "snippet": result["snippet"],

            "url": result["url"],

            "source": result["source"],

            "verification": result["verification"]

        })

    return output, note


# ============================================================
# VERIPHONE
# ============================================================

def check_veriphone(info):

    if not VERIPHONE_KEY:

        return {

            "source": "Veriphone",

            "status": "not configured"

        }

    try:

        response = requests.get(

            VERIPHONE_URL,

            params={
                "phone": info["e164"]
            },

            headers={
                "Authorization":
                    "Bearer " + VERIPHONE_KEY
            },

            timeout=REQUEST_TIMEOUT

        )

        response.raise_for_status()

        data = response.json()

        if not isinstance(data, dict):

            return {

                "source": "Veriphone",

                "status": "invalid response"

            }

        reported = (
            data.get("e164")
            or data.get("international_number")
            or data.get("phone")
        )

        if (
            reported
            and digits_only(reported)
            != digits_only(info["e164"])
        ):

            return {

                "source": "Veriphone",

                "status": "number mismatch"

            }

        if data.get("status") != "success":

            return {

                "source": "Veriphone",

                "status": "no usable data"

            }

        return {

            "source": "Veriphone",

            "status": "ok",

            "valid": data.get(
                "phone_valid"
            ),

            "carrier": data.get(
                "carrier"
            ),

            "type": data.get(
                "phone_type"
            ),

            "region": data.get(
                "phone_region"
            )

        }

    except requests.HTTPError as error:

        code = (
            error.response.status_code
            if error.response is not None
            else "unknown"
        )

        return {

            "source": "Veriphone",

            "status": f"http_{code}"

        }

    except (
        requests.RequestException,
        ValueError
    ):

        return {

            "source": "Veriphone",

            "status": "unavailable"

        }


# ============================================================
# LATITUDE235
# ============================================================

def check_latitude(info):

    if not LATITUDE_KEY:

        return {

            "source": "Latitude235",

            "status": "not configured"

        }

    african_countries = {

        "ZA", "NG", "KE", "GH", "TZ",
        "UG", "ZM", "ZW", "BW", "NA",
        "MZ", "MW", "RW", "ET", "EG",
        "MA", "TN", "DZ", "SN", "CI",
        "CM", "AO", "CD", "MU", "LS",
        "SZ"

    }

    if info["country"] not in african_countries:

        return {

            "source": "Latitude235",

            "status": "not applicable"

        }

    try:

        response = requests.get(

            LATITUDE_URL,

            params={
                "number": info["e164"]
            },

            headers={
                "x-api-key": LATITUDE_KEY
            },

            timeout=REQUEST_TIMEOUT

        )

        response.raise_for_status()

        data = response.json()

        if not isinstance(data, dict):

            return {

                "source": "Latitude235",

                "status": "invalid response"

            }

        reported = (
            data.get("e164")
            or data.get("number")
        )

        if (
            reported
            and digits_only(reported)
            != digits_only(info["e164"])
        ):

            return {

                "source": "Latitude235",

                "status": "number mismatch"

            }

        if "valid" not in data:

            return {

                "source": "Latitude235",

                "status": "no usable data"

            }

        return {

            "source": "Latitude235",

            "status": "ok",

            "valid": data.get("valid"),

            "carrier": data.get("carrier"),

            "type": data.get("type"),

            "region": data.get("country")

        }

    except requests.HTTPError as error:

        code = (
            error.response.status_code
            if error.response is not None
            else "unknown"
        )

        return {

            "source": "Latitude235",

            "status": f"http_{code}"

        }

    except (
        requests.RequestException,
        ValueError
    ):

        return {

            "source": "Latitude235",

            "status": "unavailable"

        }


# ============================================================
# PROVIDER CROSS-CHECK
# ============================================================

def check_providers(info):

    checks = [

        {

            "source": "libphonenumber",

            "status": "ok",

            "valid": info["valid"],

            "carrier": info["original_carrier"],

            "type": info["type"],

            "region": info["numbering_area"]

        }

    ]

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        future_veriphone = executor.submit(
            check_veriphone,
            info
        )

        future_latitude = executor.submit(
            check_latitude,
            info
        )

        checks.append(
            future_veriphone.result()
        )

        checks.append(
            future_latitude.result()
        )

    return checks


# ============================================================
# MAIN LOOKUP ENDPOINT
# ============================================================

@app.route(
    "/lookup",
    methods=["GET"]
)
def lookup():

    raw = request.args.get(
        "number", ""
    )

    region = request.args.get(
        "region",
        DEFAULT_REGION
    ).upper()

    if not re.fullmatch(
        r"[A-Z]{2}",
        region
    ):

        return jsonify({

            "error": (
                "Region must be a two-letter "
                "country code."
            )

        }), 400

    try:

        info = normalize_number(
            raw,
            region
        )

    except ValueError as error:

        return jsonify({

            "error": str(error)

        }), 400

    if not info["valid"]:

        return jsonify({

            "number": info,

            "checks": [],

            "mentions": [],

            "note": (
                "Number does not match a valid "
                "numbering-plan format."
            )

        })

    checks = check_providers(
        info
    )

    mentions, note = search_public_mentions(
        info
    )

    return jsonify({

        "number": info,

        "checks": checks,

        "mentions": mentions,

        "note": note

    })


# ============================================================
# START SERVER
# ============================================================

if __name__ == "__main__":

    port = int(
        os.environ.get(
            "PORT",
            5000
        )
    )

    app.run(

        host="0.0.0.0",

        port=port,

        debug=False

    )
