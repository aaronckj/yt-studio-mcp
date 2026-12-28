from __future__ import annotations

from yt_studio_mcp.client import YT
from yt_studio_mcp.tools import analytics
from yt_studio_mcp.tools.analytics import compute_period_diff

from .fakes import FakeData, Req, ToolCapture, tools_of, video


class FakeReports:
    def __init__(self, responses: list[dict] | None = None):
        self.calls: list[dict] = []
        self._responses = list(responses or [])

    def query(self, **kw):
        self.calls.append(kw)
        res = self._responses.pop(0) if self._responses else {"columnHeaders": [], "rows": []}
        return Req(res)


class FakeAnalytics:
    def __init__(self, responses: list[dict] | None = None):
        self._reports = FakeReports(responses)

    def reports(self):
        return self._reports


def _make_yt(monkeypatch, responses: list[dict], videos: dict[str, dict] | None = None):
    data = FakeData(videos)
    an = FakeAnalytics(responses)
    yt = YT(data_service=data, analytics_service=an)
    monkeypatch.setattr(analytics, "get_yt", lambda: yt)
    return an._reports, data


def test_compute_period_diff_basic_and_zero_baseline():
    delta, pct = compute_period_diff(
        {"views": 100, "estimatedMinutesWatched": 50.5, "subscribersGained": 0},
        {"views": 150, "estimatedMinutesWatched": 40.0, "subscribersGained": 5},
    )
    assert delta == {"views": 50, "estimatedMinutesWatched": -10.5, "subscribersGained": 5}
    assert pct == {"views": 50.0, "estimatedMinutesWatched": -20.79, "subscribersGained": None}


def test_top_videos_without_and_with_titles_chunks_50(monkeypatch):
    # 55 videos forces two batched videos().list calls (50 + 5).
    rows = [[f"vid{i:05d}", 1000 - i, 500 - i] for i in range(55)]
    videos = {f"vid{i:05d}": video(f"vid{i:05d}", title=f"Title {i}") for i in range(54)}
    # vid00054 intentionally missing (e.g. deleted video)

    # Without include_titles: no Data API call
    reports, data = _make_yt(
        monkeypatch,
        [
            {
                "columnHeaders": [
                    {"name": "video"},
                    {"name": "views"},
                    {"name": "estimatedMinutesWatched"},
                ],
                "rows": rows[:2],
            }
        ],
        videos,
    )
    t = tools_of(analytics)
    out = t["top_videos"]("2026-01-01", "2026-01-31", limit=2)
    assert out == [
        {"video": "vid00000", "views": 1000, "estimatedMinutesWatched": 500},
        {"video": "vid00001", "views": 999, "estimatedMinutesWatched": 499},
    ]
    assert reports.calls[0]["maxResults"] == 2

    # With include_titles=True: resolves 55 ids cleanly across 2 batches
    reports, data = _make_yt(
        monkeypatch,
        [
            {
                "columnHeaders": [
                    {"name": "video"},
                    {"name": "views"},
                    {"name": "estimatedMinutesWatched"},
                ],
                "rows": rows,
            }
        ],
        videos,
    )
    out = t["top_videos"]("2026-01-01", "2026-01-31", limit=55, include_titles=True)
    assert len(out) == 55
    assert out[0]["title"] == "Title 0"
    assert out[53]["title"] == "Title 53"
    assert out[54]["title"] is None


def test_video_retention_query_and_validation(monkeypatch):
    reports, _ = _make_yt(
        monkeypatch,
        [
            {
                "columnHeaders": [
                    {"name": "elapsedVideoTimeRatio"},
                    {"name": "audienceWatchRatio"},
                    {"name": "relativeRetentionPerformance"},
                ],
                "rows": [[0.1, 0.82, 0.55], [0.5, 0.44, 0.61]],
            }
        ],
    )
    t = tools_of(analytics)
    out = t["video_retention"]("dQw4w9WgXcQ", "2026-01-01", "2026-01-31")
    assert len(out) == 2
    assert out[0]["audienceWatchRatio"] == 0.82
    assert reports.calls[0] == {
        "ids": "channel==MINE",
        "startDate": "2026-01-01",
        "endDate": "2026-01-31",
        "metrics": "audienceWatchRatio,relativeRetentionPerformance",
        "dimensions": "elapsedVideoTimeRatio",
        "filters": "video==dQw4w9WgXcQ;audienceType==ORGANIC",
        "sort": "elapsedVideoTimeRatio",
    }

    assert "error" in t["video_retention"]("bad;id", "2026-01-01", "2026-01-31")[0]
    assert "error" in t["video_retention"]("dQw4w9WgXcQ", "2026-01-01", "2026-01-31", "BOGUS")[0]
    assert len(reports.calls) == 1  # rejected before spending API call


def test_traffic_sources_channel_and_video(monkeypatch):
    reports, _ = _make_yt(
        monkeypatch,
        [
            {
                "columnHeaders": [
                    {"name": "insightTrafficSourceType"},
                    {"name": "views"},
                    {"name": "estimatedMinutesWatched"},
                ],
                "rows": [["YT_SEARCH", 400, 900]],
            },
            {
                "columnHeaders": [
                    {"name": "insightTrafficSourceType"},
                    {"name": "views"},
                    {"name": "estimatedMinutesWatched"},
                ],
                "rows": [["RELATED_VIDEO", 120, 300]],
            },
        ],
    )
    t = tools_of(analytics)
    out = t["traffic_sources"]("2026-01-01", "2026-01-31", limit=500)
    assert out == [{"insightTrafficSourceType": "YT_SEARCH", "views": 400,
                    "estimatedMinutesWatched": 900}]
    assert "filters" not in reports.calls[0]
    assert reports.calls[0]["maxResults"] == 200

    out_v = t["traffic_sources"]("2026-01-01", "2026-01-31", video_id="abcDEF12345")
    assert out_v[0]["insightTrafficSourceType"] == "RELATED_VIDEO"
    assert reports.calls[1]["filters"] == "video==abcDEF12345"

    assert "error" in t["traffic_sources"]("2026-01-01", "2026-01-31", video_id="a,b")[0]


def test_search_terms_caps_limit_at_25_and_filters(monkeypatch):
    reports, _ = _make_yt(
        monkeypatch,
        [
            {
                "columnHeaders": [
                    {"name": "insightTrafficSourceDetail"},
                    {"name": "views"},
                    {"name": "estimatedMinutesWatched"},
                ],
                "rows": [["history of pizza", 90, 210]],
            }
        ],
    )
    t = tools_of(analytics)
    out = t["search_terms"]("2026-01-01", "2026-01-31", video_id="abcDEF12345", limit=100)
    assert out == [{"insightTrafficSourceDetail": "history of pizza", "views": 90,
                    "estimatedMinutesWatched": 210}]
    assert reports.calls[0]["dimensions"] == "insightTrafficSourceDetail"
    assert reports.calls[0]["filters"] == "insightTrafficSourceType==YT_SEARCH;video==abcDEF12345"
    assert reports.calls[0]["maxResults"] == 25
    assert reports.calls[0]["sort"] == "-views"

    assert "error" in t["search_terms"]("2026-01-01", "2026-01-31", video_id="x;y")[0]


def test_audience_demographics_and_geography(monkeypatch):
    reports, _ = _make_yt(
        monkeypatch,
        [
            {
                "columnHeaders": [
                    {"name": "ageGroup"},
                    {"name": "gender"},
                    {"name": "viewerPercentage"},
                ],
                "rows": [["age25-34", "male", 34.5]],
            },
            {
                "columnHeaders": [
                    {"name": "country"},
                    {"name": "views"},
                    {"name": "estimatedMinutesWatched"},
                    {"name": "averageViewDuration"},
                    {"name": "subscribersGained"},
                ],
                "rows": [["US", 500, 1200, 144, 12]],
            },
        ],
    )
    t = tools_of(analytics)
    demo = t["audience_demographics"]("2026-01-01", "2026-01-31")
    assert demo == [{"ageGroup": "age25-34", "gender": "male", "viewerPercentage": 34.5}]
    assert reports.calls[0]["dimensions"] == "ageGroup,gender"
    assert reports.calls[0]["metrics"] == "viewerPercentage"

    geo = t["geography_report"]("2026-01-01", "2026-01-31", video_id="abcDEF12345", limit=10)
    assert geo == [{"country": "US", "views": 500, "estimatedMinutesWatched": 1200,
                    "averageViewDuration": 144, "subscribersGained": 12}]
    assert reports.calls[1]["dimensions"] == "country"
    assert reports.calls[1]["filters"] == "video==abcDEF12345"
    assert reports.calls[1]["maxResults"] == 10

    assert "error" in t["audience_demographics"]("2026-01-01", "2026-01-31", video_id="!!")[0]
    assert "error" in t["geography_report"]("2026-01-01", "2026-01-31", video_id="!!")[0]


def test_compare_periods(monkeypatch):
    headers = [
        {"name": "views"},
        {"name": "estimatedMinutesWatched"},
        {"name": "averageViewDuration"},
        {"name": "subscribersGained"},
        {"name": "subscribersLost"},
    ]
    reports, _ = _make_yt(
        monkeypatch,
        [
            {"columnHeaders": headers, "rows": [[1000, 2500, 150, 20, 2]]},
            {"columnHeaders": headers, "rows": [[1500, 3000, 120, 25, 2]]},
        ],
    )
    t = tools_of(analytics)
    out = t["compare_periods"](
        "2026-01-01", "2026-01-31", "2026-02-01", "2026-02-28", video_id="abcDEF12345"
    )
    assert out["video_id"] == "abcDEF12345"
    assert out["delta"] == {
        "views": 500,
        "estimatedMinutesWatched": 500,
        "averageViewDuration": -30,
        "subscribersGained": 5,
        "subscribersLost": 0,
    }
    assert out["pct_change"] == {
        "views": 50.0,
        "estimatedMinutesWatched": 20.0,
        "averageViewDuration": -20.0,
        "subscribersGained": 25.0,
        "subscribersLost": 0.0,
    }
    assert reports.calls[0]["filters"] == "video==abcDEF12345"
    assert reports.calls[1]["filters"] == "video==abcDEF12345"

    assert "error" in t["compare_periods"](
        "2026-01-01", "2026-01-31", "2026-02-01", "2026-02-28", video_id="bad;vid"
    )


def test_compare_periods_empty_rows(monkeypatch):
    _make_yt(monkeypatch, [{"columnHeaders": [], "rows": []}, {"columnHeaders": [], "rows": []}])
    t = tools_of(analytics)
    out = t["compare_periods"]("2026-01-01", "2026-01-31", "2026-02-01", "2026-02-28")
    assert out["delta"] == {}
    assert out["pct_change"] == {}


def test_all_analytics_tools_are_read_only():
    cap = ToolCapture()
    analytics.register(cap)
    for name, ann in cap.annotations.items():
        assert ann is not None and ann.readOnlyHint is True, name
