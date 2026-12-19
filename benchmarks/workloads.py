"""EventKit API workloads using the existing public contract."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from time import perf_counter
from uuid import uuid4

import httpx

from benchmarks import dataset

API = "/api/v1"
AUTH = f"{API}/auth"
SCENARIOS = (
    "health",
    "catalog",
    "recommend-selected",
    "recommend-city",
    "recommend-heavy",
    "recommend-no-match",
    "transactions",
    "conflict",
    "login",
    "refresh",
    "mixed",
)
PUBLIC = {"health", "catalog"}


class WorkloadError(Exception):
    """A failed request or an unexpected response contract."""


@dataclass
class Session:
    email: str
    cookies: httpx.Cookies = field(default_factory=httpx.Cookies)
    csrf: str = ""
    csrf_updated: float = 0
    token: str = ""
    expires: float = 0

    def set_token(self, payload):
        self.token = payload["access_token"]
        self.expires = perf_counter() + payload["expires_in"]


class APIClient:
    def __init__(
        self, client, base_url, origin, password, timeout, csrf_refresh_seconds
    ):
        self.client = client
        self.base_url = base_url
        self.origin = origin
        self.password = password
        self.timeout = timeout
        self.csrf_refresh_seconds = csrf_refresh_seconds

    async def request(
        self,
        op,
        method,
        path,
        *,
        session=None,
        expected=(200,),
        metrics=None,
        body=None,
        params=None,
        headers=None,
        csrf=False,
        bearer=True,
    ):
        request = httpx.Request(
            method,
            self.base_url + path,
            json=body,
            params=params,
            headers={"Origin": self.origin} | (headers or {}),
        )
        if session is not None:
            session.cookies.set_cookie_header(request)
            if csrf:
                request.headers["X-CSRF-Token"] = session.csrf
            if bearer and session.token:
                request.headers["Authorization"] = f"Bearer {session.token}"

        started = perf_counter()
        try:
            async with asyncio.timeout(self.timeout):
                response = await self.client.send(request)
        except (TimeoutError, httpx.TimeoutException) as exc:
            if metrics is not None:
                metrics.record(op, "timeout", started, False)
            raise WorkloadError(f"{op}: timeout") from exc
        except httpx.RequestError as exc:
            if metrics is not None:
                metrics.record(op, "transport_error", started, False)
            raise WorkloadError(
                f"{op}: transport error ({type(exc).__name__})"
            ) from exc

        status = response.status_code
        if metrics is not None:
            metrics.record(op, str(status), started, status in expected)
        if status not in expected:
            raise WorkloadError(f"{op}: HTTP {status}, expected {expected}")
        if session is not None and response.headers.get_list("set-cookie"):
            session.cookies.extract_cookies(response)
        return response

    async def csrf(self, session, metrics=None):
        response = await self.request(
            "getCsrf",
            "GET",
            f"{AUTH}/csrf",
            session=session,
            bearer=False,
            metrics=metrics,
        )
        session.csrf = response.json()["csrf_token"]
        session.csrf_updated = perf_counter()

    async def login(self, session, metrics=None):
        response = await self.request(
            "login",
            "POST",
            f"{AUTH}/login",
            session=session,
            csrf=True,
            bearer=False,
            body={"email": session.email, "password": self.password},
            metrics=metrics,
        )
        session.set_token(response.json())

    async def refresh(self, session, metrics=None):
        response = await self.request(
            "refresh",
            "POST",
            f"{AUTH}/refresh",
            session=session,
            csrf=True,
            bearer=False,
            metrics=metrics,
        )
        session.set_token(response.json())

    async def register(self, email, role):
        session = Session(email)
        await self.csrf(session)
        await self.request(
            "register",
            "POST",
            f"{AUTH}/register",
            session=session,
            csrf=True,
            expected=(201,),
            body={
                "email": email,
                "password": self.password,
                "name": f"Benchmark {role}",
                "role": role,
            },
        )
        await self.login(session)
        await self.csrf(session)
        return session


def new_key():
    return {"Idempotency-Key": str(uuid4())}


def version(payload):
    return {"If-Match": f'"{payload["version"]}"'}


async def create_event(api, session, body, metrics=None):
    response = await api.request(
        "createEvent",
        "POST",
        f"{API}/events",
        session=session,
        expected=(201,),
        body=body,
        metrics=metrics,
    )
    return response.json()


async def recommend(api, session, event_id, venue, metrics=None):
    response = await api.request(
        "generateRecommendations",
        "POST",
        f"{API}/events/{event_id}/recommendation-runs",
        session=session,
        expected=(201,),
        body={"venue_id": venue, "max_bundles": 3},
        headers=new_key(),
        metrics=metrics,
    )
    return response.json()


async def seed(api, namespace, size, users, start_at):
    city = dataset.MVP_CITY
    reference = await api.request("getReference", "GET", f"{API}/reference")
    if city not in {entry["id"] for entry in reference.json()["cities"]}:
        raise WorkloadError("Moscow is missing from the reference seed")
    for collection in ("venues", "offers"):
        page = await api.request(
            "checkEmptyCatalog",
            "GET",
            f"{API}/{collection}",
            params={"city_id": city, "limit": 1},
        )
        if page.json()["total"]:
            raise WorkloadError("Seed requires an empty benchmark catalog in Moscow")
    if start_at is None:
        start_at = (
            (datetime.now(UTC) + timedelta(days=14))
            .replace(
                hour=7,
                minute=0,
                second=0,
                microsecond=0,
            )
            .isoformat()
        )
    start = datetime.fromisoformat(start_at)
    if start.tzinfo is None:
        raise WorkloadError("The benchmark start date must include a time zone")
    availability = {
        "starts_at": (start - timedelta(hours=2)).isoformat(),
        "ends_at": (start + timedelta(hours=11)).isoformat(),
        "status": "available",
    }

    seller = await api.register(f"{namespace}-seller@example.com", "seller")
    company = await api.request(
        "createCompany",
        "POST",
        f"{API}/seller/company",
        session=seller,
        expected=(201,),
        body={
            "name": "Benchmark supplier",
            "description": "Synthetic benchmark supplier",
            "contact_email": seller.email,
            "contact_phone": "+79990001122",
            "city_ids": [city],
        },
    )
    venue_count, offer_count = dataset.SIZES[size]
    listings = (
        ("venues", "Venue", dataset.venues(city, venue_count)),
        ("offers", "Offer", dataset.offers(city, offer_count)),
    )
    primary_venue = None
    for collection, name, bodies in listings:
        for index, body in enumerate(bodies):
            root = f"{API}/seller/{collection}"
            created = await api.request(
                f"create{name}",
                "POST",
                root,
                session=seller,
                body=body,
                expected=(201,),
            )
            listing = created.json()
            path = f"{root}/{listing['id']}"
            if index < (1 if collection == "venues" else 2):
                await api.request(
                    f"create{name}Availability",
                    "POST",
                    f"{path}/availability",
                    session=seller,
                    body=availability,
                    expected=(201,),
                )
                current = await api.request(
                    f"getSeller{name}", "GET", path, session=seller
                )
                listing = current.json()
            await api.request(
                f"set{name}Status",
                "POST",
                f"{path}/status",
                session=seller,
                body={"status": "published"},
                headers=version(listing),
            )
            if collection == "venues" and index == 0:
                primary_venue = listing["id"]

    customers = []
    for index in range(users):
        actor = await api.register(
            f"{namespace}-customer-{index}@example.com", "customer"
        )
        normal = await create_event(api, actor, dataset.event(city, start_at))
        no_match = await create_event(
            api, actor, dataset.event(city, start_at, no_match=True)
        )
        customers.append(
            {"email": actor.email, "event": normal["id"], "no_match": no_match["id"]}
        )
    return {
        "schema_version": 1,
        "size": size,
        "city": city,
        "starts_at": start_at,
        "venue": primary_venue,
        "supplier": company.json()["id"],
        "seller_email": seller.email,
        "customers": customers,
    }


@dataclass
class Actor:
    session: Session
    event_id: str
    no_match_id: str


class Workloads:
    def __init__(self, api, manifest):
        self.api = api
        self.manifest = manifest
        self.actors = asyncio.Queue()
        self.seller = None
        self.seller_lock = asyncio.Lock()

    async def prepare(self, scenario):
        if scenario in PUBLIC:
            return
        for entry in self.manifest["customers"]:
            session = Session(entry["email"])
            if scenario != "login":
                await self.api.csrf(session)
                await self.api.login(session)
                await self.api.csrf(session)
            self.actors.put_nowait(Actor(session, entry["event"], entry["no_match"]))
        if scenario in {"transactions", "mixed"}:
            self.seller = Session(self.manifest["seller_email"])
            await self.api.csrf(self.seller)
            await self.api.login(self.seller)
            await self.api.csrf(self.seller)

    async def fresh(self, session, metrics):
        if session.expires - perf_counter() < 30:
            await self.api.csrf(session, metrics)
            await self.api.refresh(session, metrics)

    async def run(self, scenario, index, actor, metrics):
        if scenario == "health":
            response = await self.api.request(
                "healthLive", "GET", "/health/live", metrics=metrics
            )
            if response.json()["status"] != "ok":
                raise WorkloadError("healthLive: unexpected status")
            return
        if scenario == "catalog":
            venues = index % 2 == 0
            op, path = ("listVenues", "venues") if venues else ("listOffers", "offers")
            city = self.manifest.get("city", dataset.MVP_CITY)
            page = {"city_id": city, "limit": 10, "offset": (index // 2 % 3) * 10}
            page |= (
                {"guests_count": 70, "format": "talks"}
                if venues
                else {"category": ("av", "catering")[index // 2 % 2], "kind": "service"}
            )
            response = await self.api.request(
                op, "GET", f"{API}/{path}", params=page, metrics=metrics
            )
            if self.manifest and (response.json()["total"] < 1):
                raise WorkloadError(f"{op}: the seeded catalog is empty")
            return
        session = actor.session
        if scenario == "login":
            anonymous = Session(session.email)
            await self.api.csrf(anonymous, metrics)
            await self.api.login(anonymous, metrics)
            return
        if scenario == "refresh":
            if perf_counter() - session.csrf_updated >= self.api.csrf_refresh_seconds:
                await self.api.csrf(session, metrics)
            await self.api.refresh(session, metrics)
            return

        await self.fresh(session, metrics)
        if scenario == "conflict":
            await self.conflict(session, metrics)
        elif scenario == "transactions":
            await self.transaction(session, metrics)
        else:
            target = (
                actor.no_match_id
                if scenario == "recommend-no-match"
                else actor.event_id
            )
            venue = self.manifest["venue"] if scenario == "recommend-selected" else None
            result = await recommend(self.api, session, target, venue, metrics)
            expected = "no_match" if scenario == "recommend-no-match" else "ok"
            if result["status"] != expected or bool(result["bundles"]) != (
                expected == "ok"
            ):
                raise WorkloadError(f"{scenario}: unexpected business result")

    async def event(self, session, metrics):
        return await create_event(
            self.api,
            session,
            dataset.event(self.manifest["city"], self.manifest["starts_at"]),
            metrics,
        )

    async def update(self, session, event, attendees, metrics, expected=(200,)):
        return await self.api.request(
            "updateEvent",
            "PATCH",
            f"{API}/events/{event['id']}",
            session=session,
            headers=version(event),
            body={"guests_count": attendees},
            expected=expected,
            metrics=metrics,
        )

    async def conflict(self, session, metrics):
        event = await self.event(session, metrics)
        responses = await asyncio.gather(
            *(
                self.update(session, event, count, metrics, (200, 409))
                for count in (71, 72)
            ),
            return_exceptions=True,
        )
        for response in responses:
            if isinstance(response, BaseException):
                raise response
        if sorted(response.status_code for response in responses) != [200, 409]:
            raise WorkloadError(
                "conflict: expected exactly one commit and one version conflict"
            )
        rejected = next(
            response for response in responses if response.status_code == 409
        )
        if rejected.json()["error"]["code"] != "VERSION_CONFLICT":
            raise WorkloadError("conflict: expected VERSION_CONFLICT")

    async def transaction(self, session, metrics):
        event = await self.event(session, metrics)
        await self.update(session, event, 71, metrics)
        result = await recommend(
            self.api, session, event["id"], self.manifest["venue"], metrics
        )
        if result["status"] != "ok" or not result["bundles"]:
            raise WorkloadError("transactions: expected a usable recommendation")
        body = {
            "run_id": result["id"],
            "bundle_id": result["bundles"][0]["id"],
            "contact_name": "Benchmark customer",
            "contact_email": session.email,
            "message": "Synthetic benchmark inquiry",
        }
        inquiry = await self.api.request(
            "createInquiry",
            "POST",
            f"{API}/events/{event['id']}/inquiries",
            session=session,
            headers=new_key(),
            body=body,
            expected=(201,),
            metrics=metrics,
        )
        item = next(
            (
                entry
                for entry in inquiry.json()["items"]
                if entry["company_id"] == self.manifest["supplier"]
            ),
            None,
        )
        if item is None:
            raise WorkloadError(
                "transactions: inquiry did not contain the benchmark supplier"
            )
        async with self.seller_lock:
            await self.fresh(self.seller, metrics)
        await self.api.request(
            "decideInquiry",
            "POST",
            f"{API}/seller/inquiries/{item['id']}/decision",
            session=self.seller,
            headers=version(item),
            body={"status": "accepted"},
            metrics=metrics,
        )
