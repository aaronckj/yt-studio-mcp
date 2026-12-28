"""YouTube Analytics tools."""

from __future__ import annotations

import re

from mcp.types import ToolAnnotations

from ..client import get_yt

_VIDEO_ID_RE = re.compile(r"[A-Za-z0-9_-]{6,20}")
_AUDIENCE_TYPES = ("ORGANIC", "AD_INSTREAM", "AD_INDISPLAY")
_DEFAULT_COMPARE_METRICS = (
    "views,estimatedMinutesWatched,averageViewDuration,subscribersGained,subscribersLost"
)


def _rows_to_dicts(res: dict) -> list[dict]:
    headers = [h["name"] for h in res.get("columnHeaders", [])]
    return [dict(zip(headers, row, strict=False)) for row in res.get("rows", [])]


def _valid_video_id(video_id: str) -> bool:
    # Interpolated into the filters expression; ";" or "," would let a caller
    # rewrite the query.
    return bool(_VIDEO_ID_RE.fullmatch(video_id or ""))


def _fetch_video_titles(yt, video_ids: list[str]) -> dict[str, str]:
    """Fetch video titles in 50-id batches (1 Data API unit per batch)."""
    titles: dict[str, str] = {}
    unique_ids = list(dict.fromkeys(v for v in video_ids if v))
    for i in range(0, len(unique_ids), 50):
        chunk = unique_ids[i : i + 50]
        res = yt.call(
            yt.data.videos().list(part="snippet", id=",".join(chunk)),
            op="list",
        )
        for item in res.get("items", []):
            titles[item["id"]] = item.get("snippet", {}).get("title")
    return titles


def compute_period_diff(
    period_a: dict[str, float | int], period_b: dict[str, float | int]
) -> tuple[dict[str, float | int], dict[str, float | None]]:
    """Return (delta, pct_change) from baseline period_a to period_b."""
    delta: dict[str, float | int] = {}
    pct_change: dict[str, float | None] = {}
    keys = list(dict.fromkeys([*period_a.keys(), *period_b.keys()]))
    for key in keys:
        a = period_a.get(key, 0)
        b = period_b.get(key, 0)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            diff = b - a
            delta[key] = round(diff, 4) if isinstance(diff, float) else diff
            pct_change[key] = round((diff / a) * 100, 2) if a != 0 else None
    return delta, pct_change


def _query(yt, **params) -> list[dict]:
    res = yt.call(
        yt.analytics.reports().query(ids="channel==MINE", **params),
        op="analytics.query",
    )
    return _rows_to_dicts(res)


def register(mcp) -> None:
    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def channel_report(
        start: str,
        end: str,
        metrics: str = "views,estimatedMinutesWatched,subscribersGained,subscribersLost",
        dimensions: str = "day",
    ) -> list[dict]:
        """Channel analytics between start/end (YYYY-MM-DD)."""
        yt = get_yt()
        return _query(
            yt,
            startDate=start,
            endDate=end,
            metrics=metrics,
            dimensions=dimensions,
            sort=dimensions.split(",")[0],
        )

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def video_report(
        video_id: str,
        start: str,
        end: str,
        metrics: str = "views,estimatedMinutesWatched,averageViewDuration,likes,comments",
    ) -> list[dict]:
        """Per-video analytics between start/end (YYYY-MM-DD)."""
        if not _valid_video_id(video_id):
            return [{"error": f"invalid video id: {video_id!r}"}]
        yt = get_yt()
        return _query(
            yt,
            startDate=start,
            endDate=end,
            metrics=metrics,
            dimensions="day",
            filters=f"video=={video_id}",
            sort="day",
        )

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def top_videos(
        start: str, end: str, limit: int = 10, include_titles: bool = False
    ) -> list[dict]:
        """Top videos by views between start/end (YYYY-MM-DD).

        Set include_titles=True to resolve each video ID to its title (1 extra
        Data API quota unit per 50 videos)."""
        yt = get_yt()
        rows = _query(
            yt,
            startDate=start,
            endDate=end,
            metrics="views,estimatedMinutesWatched",
            dimensions="video",
            sort="-views",
            maxResults=limit,
        )
        if include_titles and rows:
            titles = _fetch_video_titles(yt, [str(r.get("video", "")) for r in rows])
            for row in rows:
                row["title"] = titles.get(str(row.get("video", "")))
        return rows

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def video_retention(
        video_id: str,
        start: str,
        end: str,
        audience_type: str = "ORGANIC",
    ) -> list[dict]:
        """Audience retention curve for one video between start/end (YYYY-MM-DD).

        Returns elapsedVideoTimeRatio (0.01..1.0), audienceWatchRatio, and
        relativeRetentionPerformance. audience_type: ORGANIC | AD_INSTREAM |
        AD_INDISPLAY."""
        if not _valid_video_id(video_id):
            return [{"error": f"invalid video id: {video_id!r}"}]
        if audience_type not in _AUDIENCE_TYPES:
            return [{"error": f"audience_type must be one of {'|'.join(_AUDIENCE_TYPES)}"}]
        yt = get_yt()
        return _query(
            yt,
            startDate=start,
            endDate=end,
            metrics="audienceWatchRatio,relativeRetentionPerformance",
            dimensions="elapsedVideoTimeRatio",
            filters=f"video=={video_id};audienceType=={audience_type}",
            sort="elapsedVideoTimeRatio",
        )

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def traffic_sources(
        start: str,
        end: str,
        video_id: str | None = None,
        limit: int = 25,
    ) -> list[dict]:
        """Traffic source breakdown (search, suggested, browse, external, etc.)
        between start/end (YYYY-MM-DD), optionally scoped to one video."""
        params: dict = {
            "startDate": start,
            "endDate": end,
            "metrics": "views,estimatedMinutesWatched",
            "dimensions": "insightTrafficSourceType",
            "sort": "-views",
            "maxResults": max(1, min(limit, 200)),
        }
        if video_id is not None:
            if not _valid_video_id(video_id):
                return [{"error": f"invalid video id: {video_id!r}"}]
            params["filters"] = f"video=={video_id}"
        return _query(get_yt(), **params)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def search_terms(
        start: str,
        end: str,
        video_id: str | None = None,
        limit: int = 25,
    ) -> list[dict]:
        """Top YouTube search terms driving views between start/end (YYYY-MM-DD).

        Optionally scoped to one video. YouTube Analytics caps
        insightTrafficSourceDetail queries at 25 rows."""
        filters = "insightTrafficSourceType==YT_SEARCH"
        if video_id is not None:
            if not _valid_video_id(video_id):
                return [{"error": f"invalid video id: {video_id!r}"}]
            filters = f"{filters};video=={video_id}"
        return _query(
            get_yt(),
            startDate=start,
            endDate=end,
            metrics="views,estimatedMinutesWatched",
            dimensions="insightTrafficSourceDetail",
            filters=filters,
            sort="-views",
            maxResults=max(1, min(limit, 25)),
        )

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def audience_demographics(
        start: str,
        end: str,
        video_id: str | None = None,
    ) -> list[dict]:
        """Viewer age-group and gender breakdown (viewerPercentage) between
        start/end (YYYY-MM-DD), optionally scoped to one video."""
        params: dict = {
            "startDate": start,
            "endDate": end,
            "metrics": "viewerPercentage",
            "dimensions": "ageGroup,gender",
            "sort": "ageGroup,gender",
        }
        if video_id is not None:
            if not _valid_video_id(video_id):
                return [{"error": f"invalid video id: {video_id!r}"}]
            params["filters"] = f"video=={video_id}"
        return _query(get_yt(), **params)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def geography_report(
        start: str,
        end: str,
        video_id: str | None = None,
        limit: int = 25,
    ) -> list[dict]:
        """Top viewer countries by views between start/end (YYYY-MM-DD),
        optionally scoped to one video."""
        params: dict = {
            "startDate": start,
            "endDate": end,
            "metrics": "views,estimatedMinutesWatched,averageViewDuration,subscribersGained",
            "dimensions": "country",
            "sort": "-views",
            "maxResults": max(1, min(limit, 200)),
        }
        if video_id is not None:
            if not _valid_video_id(video_id):
                return [{"error": f"invalid video id: {video_id!r}"}]
            params["filters"] = f"video=={video_id}"
        return _query(get_yt(), **params)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def compare_periods(
        start_a: str,
        end_a: str,
        start_b: str,
        end_b: str,
        video_id: str | None = None,
        metrics: str = _DEFAULT_COMPARE_METRICS,
    ) -> dict:
        """Compare channel (or single-video) totals between baseline period A
        [start_a, end_a] and period B [start_b, end_b] (YYYY-MM-DD).

        Returns period_a, period_b, delta (B - A), and pct_change (% vs A, or
        None when A is 0)."""
        extra: dict = {}
        if video_id is not None:
            if not _valid_video_id(video_id):
                return {"error": f"invalid video id: {video_id!r}"}
            extra["filters"] = f"video=={video_id}"
        yt = get_yt()
        rows_a = _query(yt, startDate=start_a, endDate=end_a, metrics=metrics, **extra)
        rows_b = _query(yt, startDate=start_b, endDate=end_b, metrics=metrics, **extra)
        vals_a = rows_a[0] if rows_a else {}
        vals_b = rows_b[0] if rows_b else {}
        delta, pct_change = compute_period_diff(vals_a, vals_b)
        out: dict = {
            "period_a": {"start": start_a, "end": end_a, "metrics": vals_a},
            "period_b": {"start": start_b, "end": end_b, "metrics": vals_b},
            "delta": delta,
            "pct_change": pct_change,
        }
        if video_id is not None:
            out["video_id"] = video_id
        return out
