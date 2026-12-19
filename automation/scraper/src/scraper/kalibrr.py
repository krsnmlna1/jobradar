import httpx

LISTING_URL = "https://www.kalibrr.id/kjs/job_board/search"

PAGE_SIZE = 100


def fetch_page(url, offset):
    response = httpx.get(url, params={"limit": PAGE_SIZE, "offset": offset,
                                      "is_work_from_home": "true"},
                         headers={"User-Agent": "Mozilla/5.0"},
                         )
    response.raise_for_status()
    return response.json()


def fetch_snapshot(url, attempts=3):
    for _ in range(attempts):
        data = fetch_listing(url)
        if data["from_alternative"] or len(data["jobs"]) == data["count"]:
            return data
    return data


def fetch_listing(url):
    first = fetch_page(url, 0)
    count = first["count"]
    alternative = first["from_alternative"]
    by_id = {job["id"]: job for job in first["jobs"]}
    offset = PAGE_SIZE
    while offset < count:
        page = fetch_page(url, offset)
        alternative = alternative or page["from_alternative"]
        for job in page["jobs"]:
            by_id[job["id"]] = job
        offset += PAGE_SIZE
    return {"count": count, "jobs": list(by_id.values()),
            "from_alternative": alternative}


def extract_jobs(data: dict):
    if data["from_alternative"]:
        raise ValueError("Server return alternative value")
    if len(data["jobs"]) != data['count']:
        raise ValueError(f"Length job: {len(data['jobs'])} count: {data['count']}")
    else:
        return data['jobs']

def to_job_in(raw):
    components = raw.get("google_location", {}).get("address_components", {})
    parts = [components.get("city"),
             components.get("region"),
             components.get("country"),
             ]
    filled = [x for x in parts if x]
    location = ", ".join(filled) or None
    data = {"source": "kalibrr",
            "ext_id": str(raw["id"]),
            "title": raw["name"],
            "company": raw["company_name"],
            "posted_at": raw["activation_date"],
            "description": raw["description"],
            "url": f"https://www.kalibrr.id/id-ID/c/{raw['company']['code']}/jobs/{raw['id']}/{raw['slug']}",
            "location": location,
            "is_remote": raw.get("is_work_from_home")
    }
    return data
