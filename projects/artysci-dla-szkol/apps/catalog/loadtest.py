"""Load test of the public catalog list (T56, US-4.7): a fixed, seeded mix of queries.

    report = run(threshold_ms=1000)    # real requests through the Django test client
    report.render()                    # count, p50, p95, max and the slowest queries
    report.passed                      # False when p95 reaches the threshold

Run it with `manage.py catalog_load_test` (dev/test settings, a database filled by
`catalog_fake_entries --count 10000`) or through the pytest test in CI. The mix covers: no filter,
every single filter, 2-4 filters together, `q` with inflected and mistyped words, `q` with filters,
deep pages and empty results. The same seed always gives the same list of URLs.
"""

import math
import random
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

from django.test import Client
from django.urls import reverse

from apps.artists.models import ArtistType, Audience
from apps.core.regions import Voivodeship

from .models import EntryKind
from .services import active_entries

DEFAULT_THRESHOLD_MS = 1000.0
DEFAULT_REPEAT = 2
SLOWEST_SHOWN = 5

TEXT_QUERIES = (
    "syntetyczny",  # the word in every name
    "syntetycznego artysty",  # inflected
    "syntetyczmy",  # one typo
    "oferta",  # in every offer title
    "spektakl teatralny",  # two words
    "warsztaty",
    "nieistniejaceslowo",  # no match
)
PRICE_LIMITS = (300, 800, 1500, 3000)
TIME_LIMITS = (45, 60, 90, 120)


@dataclass(frozen=True)
class Sample:
    url: str
    milliseconds: float
    status: int


@dataclass
class Report:
    threshold_ms: float
    samples: list[Sample] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.samples)

    def percentile(self, p: float) -> float:
        times = sorted(s.milliseconds for s in self.samples)
        if not times:
            return 0.0
        return times[min(len(times) - 1, math.ceil(p / 100 * len(times)) - 1)]

    @property
    def p50(self) -> float:
        return self.percentile(50)

    @property
    def p95(self) -> float:
        return self.percentile(95)

    @property
    def max(self) -> float:
        return max((s.milliseconds for s in self.samples), default=0.0)

    @property
    def passed(self) -> bool:
        return self.count > 0 and self.p95 < self.threshold_ms

    def slowest(self, n: int = SLOWEST_SHOWN) -> list[Sample]:
        return sorted(self.samples, key=lambda s: -s.milliseconds)[:n]

    def render(self) -> str:
        lines = [
            f"count={self.count} p50={self.p50:.0f}ms p95={self.p95:.0f}ms max={self.max:.0f}ms "
            f"threshold={self.threshold_ms:.0f}ms -> {'PASS' if self.passed else 'FAIL'}",
            "slowest:",
        ]
        lines += [f"  {s.milliseconds:7.0f} ms  {s.status}  {s.url}" for s in self.slowest()]
        return "\n".join(lines)


def _url(**params) -> str:
    query = urlencode({k: v for k, v in params.items() if v not in ("", None)})
    path = reverse("catalog:list")
    return f"{path}?{query}" if query else path


def build_mix(seed: int = 0) -> list[str]:
    """The URLs of the query mix, in a fixed order for a given seed and dictionary."""
    rng = random.Random(seed)  # noqa: S311 - a reproducible test mix, not a secret
    topics = [e.slug for e in active_entries(EntryKind.TOPIC)]
    forms = [e.slug for e in active_entries(EntryKind.FORM)]

    singles = {
        "wojewodztwo": list(Voivodeship.values),
        "rodzaj": list(ArtistType.values),
        "wiek": list(Audience.values),
        "tematyka": topics,
        "forma": forms,
        "cena_max": list(PRICE_LIMITS),
        "czas_max": list(TIME_LIMITS),
    }
    urls = [_url()]
    for name, values in singles.items():
        urls += [_url(**{name: value}) for value in values]

    def combo(size: int) -> dict:
        names = rng.sample(list(singles), size)
        return {name: rng.choice(singles[name]) for name in names}

    for size in (2, 3, 4):
        urls += [_url(**combo(size)) for _ in range(8)]
    urls += [_url(q=text) for text in TEXT_QUERIES]
    for text in TEXT_QUERIES[:6]:
        urls.append(_url(q=text, **combo(rng.randint(1, 3))))
    urls += [_url(strona=n) for n in (2, 50, 200, 400)]
    urls += [_url(strona=200, **combo(1)), _url(strona=5, q="syntetyczny")]
    urls += [_url(cena_max=1), _url(czas_max=1), _url(q="nieistniejaceslowo", rodzaj="music")]
    urls.append(_url(strona=100000))  # past the last page: 404
    return urls


def run(
    *,
    threshold_ms: float = DEFAULT_THRESHOLD_MS,
    repeat: int = DEFAULT_REPEAT,
    seed: int = 0,
) -> Report:
    """Request every URL of the mix `repeat` times and time each response."""
    client = Client(HTTP_HOST="localhost")
    urls = build_mix(seed)
    client.get(urls[0])  # warm-up (connection, caches): not counted
    report = Report(threshold_ms=threshold_ms)
    for _ in range(repeat):
        for url in urls:
            start = time.perf_counter()
            response = client.get(url)
            elapsed = (time.perf_counter() - start) * 1000
            report.samples.append(Sample(url, elapsed, response.status_code))
    return report


def unexpected(report: Report) -> list[Sample]:
    """Responses that are neither a list (200) nor a page past the end (404)."""
    return [s for s in report.samples if s.status not in (200, 404)]
