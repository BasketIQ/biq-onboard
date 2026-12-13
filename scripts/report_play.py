"""Read-only, non-personal Play release snapshots for Reporting."""
import datetime as dt
import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlencode

PACKAGES = {"pro": "com.chispahoop.app", "staging": "com.chispahoop.app.staging"}
STATES = {"DRAFT", "NOT_SENT_FOR_REVIEW", "IN_REVIEW", "APPROVED_NOT_PUBLISHED",
          "NOT_APPROVED", "PUBLISHED"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url):
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["PLAY_TOKEN"]})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as r:
        return json.load(r)


def releases(package, track, read):
    parent = f"applications/{package}/tracks/{track}"
    endpoint = "https://androidpublisher.googleapis.com/androidpublisher/v3/" + parent + "/releases"
    rows, seen = [], set()
    token = ""
    while True:
        doc = read(endpoint + ("?" + urlencode({"pageToken": token}) if token else ""))
        for item in doc.get("releases", []):
            if item.get("track") not in (track, parent):
                raise ValueError("track")
            state = item["releaseLifecycleState"].removeprefix("RELEASE_LIFECYCLE_STATE_")
            if state not in STATES:
                raise ValueError("state")
            codes = sorted({int(x["versionCode"]) for x in item.get("activeArtifacts", [])})
            rows.append({"state": state, "codes": codes})
        token = doc.get("nextPageToken")
        if not token:
            return sorted(rows, key=lambda x: (x["codes"], x["state"]))
        if token in seen or len(seen) >= 50:
            raise ValueError("page")
        seen.add(token)


def capture(env, read=get):
    package = PACKAGES[env]
    results = {}
    for track in ("internal", "alpha", "beta", "production"):
        try:
            if track == "internal":
                try:
                    results[track] = releases(package, "qa", read)
                    continue
                except urllib.error.HTTPError as error:
                    if error.code != 404:
                        raise
            results[track] = releases(package, track, read)
        except urllib.error.HTTPError as error:
            results[track] = {"http": error.code}
        except (OSError, KeyError, TypeError, ValueError):
            results[track] = {"error": "invalid_or_unavailable"}
    return {"package": package, "tracks": results,
            "at": dt.datetime.now(dt.timezone.utc).isoformat()}


if __name__ == "__main__":
    snapshot = capture(os.environ["TARGET"])
    with open("play-report.json", "x", encoding="utf-8") as out:
        json.dump(snapshot, out, sort_keys=True)
    if not isinstance(snapshot["tracks"]["internal"], list) or not snapshot["tracks"]["internal"]:
        raise SystemExit("Internal track unconfirmed")
