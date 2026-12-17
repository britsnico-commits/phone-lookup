#!/usr/bin/env python3

"""
GLOBAL PHONE LOOKUP
Version 5.1

GitHub + Render deployment

Required packages:
    flask
    requests
    beautifulsoup4
    phonenumbers
    gunicorn

Render start command:
    gunicorn backend:app

Environment variables:
    BRAVE_SEARCH_API_KEY
    SCRAPEDO_TOKEN
    VERIPHONE_KEY
    LATITUDE_KEY

Features:
    - International number validation
    - Format and activity status
    - Carrier information
    - Public web searching
    - Business listing identification
    - Source verification
    - Irrelevant result filtering
    - Provider cross-checking
    - API error logging

The application does not verify private subscriber
identity or determine live device location.
"""

import os
import re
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

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

BRAVE_KEY = os.getenv(
    "BRAVE_SEARCH_API_KEY", ""
).strip()

SCRAPEDO_TOKEN = os.getenv(
    "SCRAPEDO_TOKEN", ""
).strip()

VERIPHONE_KEY = os.getenv(
    "VERIPHONE_KEY", ""
).strip()

LATITUDE_KEY = os.getenv(
    "LATITUDE_KEY", ""
).strip()

DEFAULT_REGION = "ZA"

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

MAX_RESULTS = 20

MAX_PAGE_CHECKS = 6

REQUEST_TIMEOUT = 10


# ============================================================
# FILTER CONFIGURATION
# ============================================================

BLOCKED_DOMAINS = {
    "jpnumber.com",
    "telnavi.jp"
}

BUSINESS_DOMAINS = (
    "co.za",
    "org.za",
    "gov.za",
    "ac.za",
    "worldorgs.com",
    "africabz.com",
    "thinklocal.co.za",
    "ivote.co.za",
    "infobelpro.com"
)

BLOCKED_KEYWORDS = (
    "unlock full report",
    "pay to reveal",
    "purchase report",
    "buy full report",
    "premium reverse lookup",
    "subscribe to unlock",
    "background check report"
)


# ============================================================
# ROUTES
# ============================================================

@app.get("/")
def index():

    response = send_from_directory(
        BASE_DIR,
        "phone-lookup.html"
    )

    response.headers["Cache-Control"] = "no-store"

    return response


@app.get("/health")
def health():

    return jsonify({
        "status": "ok",
        "version": "5.1",
        "configured": {
            "BRAVE_SEARCH_API_KEY": bool(BRAVE_KEY),
            "SCRAPEDO_TOKEN": bool(SCRAPEDO_TOKEN),
            "VERIPHONE_KEY": bool(VERIPHONE_KEY),
            "LATITUDE_KEY": bool(LATITUDE_KEY)
        }
    })


# ============================================================
# HELPER FUNCTIONS
# ============================================================

def digits_only(value):

    return re.sub(
        r"\D",
        "",
        str(value or "")
    )


def clean_text(value):

    soup = BeautifulSoup(
        str(value or ""),
        "html.parser"
    )

    return soup.get_text(
        " ",
        strip=True
    )


def get_hostname(url):

    try:

        hostname = urlparse(url).hostname or ""

        return hostname.lower().removeprefix("www.")

    except (ValueError, TypeError):

        return ""


def domain_matches(hostname, domains):

    return any(
        hostname == domain
        or hostname.endswith("." + domain)
        for domain in domains
    )


def is_blocked_domain(url):

    return domain_matches(
        get_hostname(url),
        BLOCKED_DOMAINS
    )


def is_business_url(url):

    try:

        parsed = urlparse(url)

        if parsed.scheme != "https":
            return False

        if not parsed.hostname:
            return False

        if parsed.username or parsed.password:
            return False

        return domain_matches(
            get_hostname(url),
            BUSINESS_DOMAINS
        )

    except (ValueError, TypeError):

        return False


# ============================================================
# NUMBER NORMALIZATION
# ============================================================

def normalize_number(raw, region="ZA"):

    if not isinstance(raw, str):
        raise ValueError("Invalid phone number.")

    raw = raw.strip()

    if not re.fullmatch(
        r"[+\d\s().-]{5,64}",
        raw
    ):
        raise ValueError(
            "Enter a complete telephone number."
        )

    if not re.fullmatch(r"[A-Z]{2}", region):
        raise ValueError("Invalid country code.")

    try:

        number = phonenumbers.parse(
            raw,
            region
        )

    except phonenumbers.NumberParseException:

        raise ValueError(
            "Could not parse the telephone number."
        )

    if not phonenumbers.is_possible_number(number):

        raise ValueError(
            "Number is not possible under its numbering plan."
        )

    valid = phonenumbers.is_valid_number(number)

    number_type = phonenumbers.number_type(number)

    type_names = {
        PhoneNumberType.FIXED_LINE: "Fixed line",
        PhoneNumberType.MOBILE: "Mobile",
        PhoneNumberType.FIXED_LINE_OR_MOBILE: "Fixed line or mobile",
        PhoneNumberType.VOIP: "VoIP",
        PhoneNumberType.TOLL_FREE: "Toll-free",
        PhoneNumberType.PREMIUM_RATE: "Premium rate",
        PhoneNumberType.SHARED_COST: "Shared cost"
    }

    return {
        "e164": phonenumbers.format_number(
            number,
            phonenumbers.PhoneNumberFormat.E164
        ),

        "international": phonenumbers.format_number(
            number,
            phonenumbers.PhoneNumberFormat.INTERNATIONAL
        ),

        "national": phonenumbers.format_number(
            number,
            phonenumbers.PhoneNumberFormat.NATIONAL
        ),

        "country": (
            phonenumbers.region_code_for_number(number)
            or region
        ),

        "valid": valid,

        "format_status": (
            "VALID" if valid else "INVALID"
        ),

        "activity_status": "UNKNOWN",

        "activity_description": (
            "The number matches a recognised numbering plan, "
            "but its current service status has not been verified."
            if valid else
            "The number does not match a valid numbering-plan format."
        ),

        "type": type_names.get(
            number_type,
            "Other"
        ),

        "original_carrier": (
            carrier.name_for_number(number, "en")
            or None
        ),

        "numbering_area": (
            geocoder.description_for_number(number, "en")
            or None
        ),

        "timezones": list(
            timezone.time_zones_for_number(number)
        )
    }


# ============================================================
# NUMBER VARIATIONS
# ============================================================

def number_variations(info):

    values = [
        info["e164"],
        info["international"],
        info["national"],
        digits_only(info["e164"]),
        digits_only(info["national"])
    ]

    if info["country"] == "ZA":

        national = digits_only(info["national"])

        if len(national) == 10:

            values.extend([
                national[:3] + " " +
                national[3:6] + " " +
                national[6:],

                national[:3] + "-" +
                national[3:6] + "-" +
                national[6:]
            ])

    return list(dict.fromkeys(values))


# ============================================================
# EXACT NUMBER MATCHING
# ============================================================

def exact_number_match(text, variations):

    if not text:
        return False

    for variation in variations:

        number = digits_only(variation)

        if len(number) < 7:
            continue

        pattern = (
            r"(?<!\d)"
            + r"[\s().-]*".join(
                map(re.escape, number)
            )
            + r"(?!\d)"
        )

        if re.search(pattern, text):
            return True

    return False


# ============================================================
# IRRELEVANT RESULT FILTER
# ============================================================

def is_irrelevant_result(item, variations):

    url = item.get("url", "")

    if is_blocked_domain(url):
        return True

    title = clean_text(item.get("title", ""))
    snippet = clean_text(item.get("snippet", ""))

    combined = (title + " " + snippet).lower()

    if any(
        keyword in combined
        for keyword in BLOCKED_KEYWORDS
    ):
        return True

    searched_numbers = {
        digits_only(value)
        for value in variations
    }

    found_numbers = re.findall(
        r"(?<!\d)\d(?:[\s().-]*\d){8,13}(?!\d)",
        combined
    )

    distinct_numbers = {
        digits_only(value)
        for value in found_numbers
    }

    unrelated = distinct_numbers - searched_numbers

    # Detect consecutive number-listing pages.

    for searched in searched_numbers:

        if not searched.isdigit():
            continue

        if len(searched) < 9:
            continue

        target = int(searched)

        nearby = 0

        for candidate in unrelated:

            if not candidate.isdigit():
                continue

            if len(candidate) != len(searched):
                continue

            difference = abs(
                int(candidate) - target
            )

            if 0 < difference <= 5:
                nearby += 1

        if nearby >= 2:
            return True

    return False


# ============================================================
# EXTERNAL PROVIDER VALIDATION
# ============================================================

def check_provider(name, url, params, headers, number):

    try:

        response = requests.get(
            url,
            params=params,
            headers=headers,
            timeout=REQUEST_TIMEOUT
        )

        response.raise_for_status()

        data = response.json()

        if not isinstance(data, dict):

            return {
                "source": name,
                "status": "invalid response"
            }

        returned_number = (
            data.get("e164")
            or data.get("international_number")
            or data.get("phone")
            or data.get("number")
        )

        if returned_number:

            if digits_only(returned_number) != digits_only(number):

                return {
                    "source": name,
                    "status": "number mismatch"
                }

        if name == "Veriphone":

            if data.get("status") != "success":

                return {
                    "source": name,
                    "status": "no usable data"
                }

            return {
                "source": name,
                "status": "ok",
                "valid": data.get("phone_valid"),
                "carrier": data.get("carrier"),
                "type": data.get("phone_type"),
                "region": data.get("phone_region")
            }

        if name == "Latitude235":

            if "valid" not in data:

                return {
                    "source": name,
                    "status": "no usable data"
                }

            return {
                "source": name,
                "status": "ok",
                "valid": data.get("valid"),
                "carrier": data.get("carrier"),
                "type": data.get("type"),
                "region": data.get("country")
            }

        return {
            "source": name,
            "status": "unknown provider"
        }

    except requests.HTTPError as error:

        code = (
            error.response.status_code
            if error.response is not None
            else "unknown"
        )

        logger.warning(
            "%s API returned HTTP %s",
            name,
            code
        )

        return {
            "source": name,
            "status": f"HTTP {code}"
        }

    except (requests.RequestException, ValueError) as error:

        logger.warning(
            "%s API unavailable: %s",
            name,
            type(error).__name__
        )

        return {
            "source": name,
            "status": "unavailable"
        }


def check_providers(info):

    results = [{
        "source": "libphonenumber",
        "status": "ok",
        "valid": info["valid"],
        "carrier": info["original_carrier"],
        "type": info["type"],
        "region": info["numbering_area"]
    }]

    jobs = []

    if VERIPHONE_KEY:

        jobs.append((
            "Veriphone",
            VERIPHONE_URL,
            {"phone": info["e164"]},
            {"Authorization": "Bearer " + VERIPHONE_KEY}
        ))

    african_countries = {
        "ZA", "NG", "KE", "GH", "TZ",
        "UG", "ZM", "ZW", "BW", "NA",
        "MZ", "MW", "RW", "ET", "EG",
        "MA", "TN", "DZ", "SN", "CI",
        "CM", "AO", "CD", "MU", "LS",
        "SZ"
    }

    if LATITUDE_KEY and info["country"] in african_countries:

        jobs.append((
            "Latitude235",
            LATITUDE_URL,
            {"number": info["e164"]},
            {"x-api-key": LATITUDE_KEY}
        ))

    if jobs:

        with ThreadPoolExecutor(max_workers=2) as executor:

            futures = [
                executor.submit(
                    check_provider,
                    name,
                    url,
                    params,
                    headers,
                    info["e164"]
                )
                for name, url, params, headers in jobs
            ]

            for future in futures:

                results.append(
                    future.result()
                )

    return results


# ============================================================
# BRAVE SEARCH
# ============================================================

def brave_search(query, country):

    if not BRAVE_KEY:
        return []

    params = {
        "q": query,
        "count": 20,
        "country": (
            country
            if country in ("ZA", "US", "GB", "AU", "CA")
            else "ALL"
        ),
        "extra_snippets": "true",
        "safesearch": "moderate"
    }

    headers = {
        "Accept": "application/json",
        "X-Subscription-Token": BRAVE_KEY
    }

    response = requests.get(
        BRAVE_URL,
        params=params,
        headers=headers,
        timeout=12
    )

    response.raise_for_status()

    return response.json().get(
        "web", {}
    ).get(
        "results", []
    )


# ============================================================
# PUBLIC BUSINESS PAGE VERIFICATION
# ============================================================

def fetch_business_page(url):

    if not is_business_url(url):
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
                timeout=10,
                allow_redirects=False,
                headers={
                    "User-Agent": "PublicPhoneLookup/5.1"
                }
            )

        response.raise_for_status()

        if not SCRAPEDO_TOKEN and response.url != url:
            return None

        soup = BeautifulSoup(
            response.text[:350000],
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
# PUBLIC WEB SEARCH
# ============================================================

def search_public_mentions(info):

    if not BRAVE_KEY:

        return [], (
            "Brave Search API key not configured."
        )

    variations = number_variations(info)

    # Two searches per lookup to limit API usage.

    queries = [
        f'"{info["e164"]}"',
        f'"{info["national"]}"'
    ]

    raw_results = []
    errors = []

    with ThreadPoolExecutor(max_workers=2) as executor:

        futures = [
            executor.submit(
                brave_search,
                query,
                info["country"]
            )
            for query in dict.fromkeys(queries)
        ]

        for future in as_completed(futures):

            try:

                raw_results.extend(
                    future.result()
                )

            except requests.HTTPError as error:

                code = (
                    error.response.status_code
                    if error.response is not None
                    else "unknown"
                )

                errors.append(f"HTTP {code}")

            except (requests.RequestException, ValueError):

                errors.append("Provider unavailable")

    candidates = []
    seen = set()

    for item in raw_results:

        url = item.get("url", "")

        parsed = urlparse(url)

        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            continue

        if is_blocked_domain(url):
            continue

        key = (
            parsed.hostname.lower().removeprefix("www.")
            + parsed.path.rstrip("/")
        )

        if key in seen:
            continue

        seen.add(key)

        title = clean_text(
            item.get("title")
        )[:180]

        snippet = clean_text(
            item.get("description")
        )[:500]

        extras = item.get(
            "extra_snippets"
        ) or []

        if not isinstance(extras, list):
            extras = []

        searchable_text = " ".join(
            [title, snippet]
            + [clean_text(x) for x in extras[:5]]
        )

        snippet_match = exact_number_match(
            searchable_text,
            variations
        )

        candidate = {
            "title": title,
            "snippet": snippet,
            "url": url,
            "source": parsed.hostname,
            "snippet_match": snippet_match,
            "page_verified": False,
            "verification": (
                "Exact number in indexed search text"
                if snippet_match
                else "Unverified"
            )
        }

        if is_irrelevant_result(
            candidate,
            variations
        ):
            continue

        if snippet_match or is_business_url(url):

            candidates.append(candidate)

    # Verify selected public business pages.

    page_candidates = [
        item
        for item in candidates
        if is_business_url(item["url"])
    ][:MAX_PAGE_CHECKS]

    if page_candidates:

        with ThreadPoolExecutor(max_workers=3) as executor:

            futures = {
                executor.submit(
                    fetch_business_page,
                    item["url"]
                ): item
                for item in page_candidates
            }

            for future in as_completed(futures):

                item = futures[future]

                try:

                    page_text = future.result()

                except Exception:

                    page_text = None

                if page_text and exact_number_match(
                    page_text,
                    variations
                ):

                    item["page_verified"] = True

                    item["verification"] = (
                        "Exact number confirmed on public business page"
                    )

    accepted = []

    for item in candidates:

        if is_blocked_domain(item["url"]):
            continue

        if is_irrelevant_result(item, variations):
            continue

        if item["snippet_match"] or item["page_verified"]:

            accepted.append(item)

    accepted.sort(
        key=lambda item: (
            not item["page_verified"],
            item["source"]
        )
    )

    output = []

    for item in accepted[:MAX_RESULTS]:

        output.append({
            "title": item["title"],
            "snippet": item["snippet"],
            "url": item["url"],
            "source": item["source"],
            "verification": item["verification"],
            "page_verified": item["page_verified"]
        })

    if output:

        note = (
            f"Found {len(output)} relevant public web mentions "
            "containing the complete telephone number."
        )

    elif errors and not raw_results:

        note = (
            "Search provider error: "
            + ", ".join(sorted(set(errors)))
        )

    else:

        note = (
            "No relevant exact-number public mentions returned "
            "by the configured search index."
        )

    return output, note


# ============================================================
# BUSINESS NAME EXTRACTION
# ============================================================

def extract_business_label(title):

    if not title:
        return None

    label = re.split(
        r"\s+[|–—]\s+|\s+-\s+|,\s*(?:Pretoria|South Africa|Gauteng)\b",
        title,
        maxsplit=1,
        flags=re.IGNORECASE
    )[0].strip()

    label = re.sub(
        r"\s*\b(?:phone|address|hours|reviews)\b.*$",
        "",
        label,
        flags=re.IGNORECASE
    ).strip(" ,:-")

    if not 3 <= len(label) <= 90:
        return None

    rejected = (
        "search",
        "phone lookup",
        "reverse",
        "contact us",
        "unknown",
        "who called"
    )

    if label.lower().startswith(rejected):
        return None

    return label


def build_business_summary(mentions):

    listings = []

    for item in mentions:

        if not is_business_url(item["url"]):
            continue

        name = extract_business_label(
            item["title"]
        )

        if not name:
            continue

        listings.append({
            "name": name,
            "source": item["source"],
            "url": item["url"],
            "verification": item["verification"],
            "page_verified": item.get(
                "page_verified",
                False
            )
        })

    listings.sort(
        key=lambda item: (
            not item["page_verified"],
            item["source"]
        )
    )

    if not listings:

        return {
            "primary_name": None,
            "status": "No supported business name found",
            "confidence": "Not established",
            "listings": []
        }

    primary = listings[0]["name"]

    verified_count = sum(
        1
        for item in listings
        if item["page_verified"]
    )

    return {
        "primary_name": primary,
        "status": "Public business listing name found",
        "confidence": (
            f"{verified_count} listing page(s) "
            "confirmed the complete number. "
            "The name is a source-attributed listing label, "
            "not a verified legal identity."
        ),
        "listings": listings[:10]
    }


# ============================================================
# MAIN LOOKUP ENDPOINT
# ============================================================

@app.get("/lookup")
def lookup():

    raw = request.args.get(
        "number",
        ""
    )

    region = request.args.get(
        "region",
        DEFAULT_REGION
    ).upper()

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
            "note": "Invalid numbering-plan format.",
            "business": build_business_summary([])
        })

    with ThreadPoolExecutor(max_workers=2) as executor:

        checks_future = executor.submit(
            check_providers,
            info
        )

        search_future = executor.submit(
            search_public_mentions,
            info
        )

        checks = checks_future.result()

        mentions, note = search_future.result()

    business = build_business_summary(
        mentions
    )

    return jsonify({
        "number": info,
        "checks": checks,
        "mentions": mentions,
        "note": note,
        "business": business
    })


# ============================================================
# START SERVER
# ============================================================

if __name__ == "__main__":

    port = int(
        os.getenv("PORT", "5000")
    )

    app.run(
        host="0.0.0.0",
        port=port,
        debug=False
    )
