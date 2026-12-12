"""Safe placement helpers for the Video Studio timeline."""
from __future__ import annotations


def _instance_id(item):
    return item.get("uid", item.get("sha"))


def find_nearest_video_slot(items, moving_id, target_track, desired_start, duration, timeline_end):
    """Return the closest non-overlapping start time on a video lane, or None."""
    duration = max(0.1, float(duration))
    desired_start = max(0.0, float(desired_start))
    max_start = max(0.0, float(timeline_end) - duration)
    occupied = sorted(
        (
            (max(0.0, float(item.get("timeline_start", 0.0))),
             max(0.0, float(item.get("timeline_start", 0.0)))
             + max(0.1, float(item.get("end", 0.1)) - float(item.get("start", 0.0))))
            for item in items
            if _instance_id(item) != moving_id and item.get("track") == target_track
        ),
        key=lambda interval: interval[0],
    )
    slots = []
    cursor = 0.0
    for start, end in occupied:
        high = min(max_start, start - duration)
        if high >= cursor:
            slots.append((cursor, high))
        cursor = max(cursor, end)
    if max_start >= cursor:
        slots.append((cursor, max_start))
    if not slots:
        return None
    return min(
        (max(low, min(high, desired_start)) for low, high in slots),
        key=lambda value: abs(value - desired_start),
    )


def video_lane_overlaps(clips, moving_id, target_track, new_start, duration, tolerance=0.01):
    """Check whether a proposed video placement intersects another clip on its target lane."""
    new_start = max(0.0, float(new_start))
    new_end = new_start + max(0.1, float(duration))
    for clip in clips:
        if _instance_id(clip) == moving_id or clip.get("track") != target_track:
            continue
        other_start = max(0.0, float(clip.get("timeline_start", 0.0)))
        other_end = other_start + max(
            0.1, float(clip.get("end", 0.1)) - float(clip.get("start", 0.0))
        )
        if new_start < other_end - tolerance and new_end > other_start + tolerance:
            return True
    return False
