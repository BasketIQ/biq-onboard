"""Read-only, non-personal Play release snapshots for Reporting."""
import csv
import io
from zoneinfo import ZoneInfo
import datetime as dt
import json
import os
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode

PACKAGES = {"pro": "com.chispahoop.app", "staging": "com.chispahoop.app.staging"}
STATES = {"DRAFT", "NOT_SENT_FOR_REVIEW", "IN_REVIEW", "APPROVED_NOT_PUBLISHED",
          "NOT_APPROVED", "PUBLISHED"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url):
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["PLAY_TOKEN"]})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as r:
        return decode(r.status, r.read())


def decode(status, body):
    if status == 204 and not body:
        return {"releases": []}
    if not body.strip():
        raise ValueError("empty_response")
    return json.loads(body)


def releases(package, track, read):
    parent = f"applications/{package}/tracks/{track}"
    endpoint = "https://androidpublisher.googleapis.com/androidpublisher/v3/" + parent + "/releases"
    rows, seen = [], set()
    token = ""
    while True:
        doc = read(endpoint + ("?" + urlencode({"pageToken": token}) if token else ""))
        if not isinstance(doc, dict) or not isinstance(doc.get("releases", []), list):
            raise ValueError("schema")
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


def failure(error):
    # Never copy untrusted strings (provider messages may include principals).
    out = {"http": error.code}
    if getattr(error, "reporting_phase", None) == "list":
        out["phase"] = "list"
    if error.code not in (403, 429):
        return out
    try:
        body = error.read(32768).lower()
    except OSError:
        return out
    finally:
        error.close()
    for reason, markers in (
        ("quota", (b"ratelimit", b"quota", b"limitexceeded", b"rate_limit", b"too many requests")),
        ("api_disabled", (b"accessnotconfigured", b"service_disabled", b"has not been used")),
        ("scope", (b"insufficient authentication scopes", b"access_token_scope_insufficient")),
        ("object_read", (b"storage.objects.get",)),
        ("publisher_access", (b"permissiondenied", b"permission_denied", b"insufficient permission")),
        ("forbidden", (b"forbidden",)),
    ):
        if any(marker in body for marker in markers):
            out["reason"] = reason
            break
    return out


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
            results[track] = failure(error)
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
            reason = str(error) if type(error) is ValueError and str(error) in {
                "page", "state", "track", "schema", "empty_response"} else type(error).__name__
            results[track] = {"error": reason}
    return {"package": package, "tracks": results,
            "at": dt.datetime.now(dt.timezone.utc).isoformat()}


class StatsError(ValueError):
    """Fixed diagnostic codes only; never export CSV contents."""


def parse_month(raw, month, before, *, scoped=False):
    if not raw:
        raise StatsError("empty")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif raw.startswith(b"D\0a\0"):
        encoding = "utf-16-le"
    else:
        encoding = "utf-8-sig"
    records = csv.DictReader(io.StringIO(raw.decode(encoding), newline=""), strict=True)
    # Google has exported both title-case and sentence-case labels.
    canonical = ("Date", "Country", "Package Name", "Daily Device Installs",
                 "Daily Device Uninstalls", "Daily Device Upgrades")
    aliases = {k.casefold(): k for k in canonical}
    aliases.update({"package": "Package Name", "application id": "Package Name",
                    "app id": "Package Name"})
    fields = [aliases.get(k.strip().casefold(), k.strip()) for k in records.fieldnames or []]
    if len(set(fields)) != len(fields):
        raise StatsError("duplicate_column")
    for field in ("Date", "Country", "Package Name", "Daily Device Installs"):
        # Only the fixed, authenticated bucket path establishes package scope
        # when this dimension is absent. Imports must carry the package.
        if field == "Package Name" and scoped and not any(
                "package" in x.lower() or "app id" in x.lower() for x in fields):
            continue
        if field not in fields:
            raise StatsError("missing_" + field.lower().replace(" ", "_"))
    records.fieldnames = fields
    totals, seen, suppressed = {}, set(), set()
    extras = {key: {} for key in canonical[4:] if key in fields}
    for r in records:
        if None in r or None in r.values():
            raise StatsError("row_width")
        try:
            day = dt.date.fromisoformat(r["Date"].strip())
        except ValueError:
            raise StatsError("date") from None
        region = r["Country"].strip().upper()
        value = r["Daily Device Installs"].strip()
        if r.get("Package Name", PACKAGES["pro"]).strip() != PACKAGES["pro"]:
            raise StatsError("package")
        if day.strftime("%Y%m") != month:
            raise StatsError("month")
        if not region or region in ("ALL", "TOTAL"):
            raise StatsError("region")
        if (day, region) in seen:
            raise StatsError("duplicate_region")
        seen.add((day, region))
        if day >= before:
            continue
        if not value.isascii() or not value.isdecimal() or len(value) > 15:
            suppressed.add(day)
            continue
        totals[day] = totals.get(day, 0) + int(value)
        for name, days in extras.items():
            n = r[name].strip()
            if not n.isascii() or not n.isdecimal() or len(n) > 15:
                days[day] = None
            elif days.get(day, 0) is not None:
                days[day] = days.get(day, 0) + int(n)
    for day in suppressed:
        totals.pop(day, None)
    if suppressed and not totals:
        raise StatsError("suppressed")
    return totals, suppressed, extras


def installs(raw, month, before, *, scoped=False):
    totals, suppressed, extras = parse_month(raw, month, before, scoped=scoped)
    if totals:
        day = max(totals)
        result = {"day": day.isoformat(), "devices": totals[day], "package": PACKAGES["pro"]}
        for name, key in (("Daily Device Uninstalls", "uninstalls"), ("Daily Device Upgrades", "upgrades")):
            n = extras.get(name, {}).get(day)
            if n is not None:
                result[key] = n
        if suppressed:
            result["incomplete_days"] = len(suppressed)
        result["history"] = {d.isoformat(): totals[d] for d in sorted(totals)}
        return result


STORAGE = "https://storage.googleapis.com/storage/v1/b/pubsite_prod_6298766461333913661/o"


def download(month):
    key = "stats/installs/installs_com.chispahoop.app_" + month + "_country.csv"
    try:
        return storage_read(STORAGE + "/" + quote(key, safe="") + "?alt=media")
    except urllib.error.HTTPError as error:
        if error.code != 403:
            raise
        # A missing object can return 403 when the caller lacks list permission.
        # Probe only this exact report prefix. Never infer absence on list failure.
        params = urlencode({"prefix": key, "fields": "items(name),nextPageToken", "maxResults": 2})
        try:
            page = json.loads(storage_read(STORAGE + "?" + params))
        except urllib.error.HTTPError as listing:
            error.close()
            listing.reporting_phase = "list"
            raise
        if isinstance(page, dict) and not page.get("nextPageToken") and page.get("items", []) == []:
            error.close()
            raise urllib.error.HTTPError(STORAGE, 404, "not generated", None, None) from None
        raise


def storage_read(url):
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["STATS_TOKEN"]})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
        raw = response.read(8_000_001)
        if len(raw) > 8_000_000:
            raise StatsError("size")
        return raw


def statistics(before, read=download):
    for date in (before, before.replace(day=1) - dt.timedelta(days=1)):
        try:
            month = date.strftime("%Y%m")
            data = installs(read(month), month, before, scoped=read is download)
            if data:
                return data
        except urllib.error.HTTPError as error:
            if error.code != 404:
                return failure(error)
        except StatsError as error:
            return {"error": str(error)}
        except UnicodeError:
            return {"error": "encoding"}
        except csv.Error:
            return {"error": "csv"}
        except TimeoutError:
            return {"error": "timeout"}
        except OSError:
            return {"error": "download"}
        except (KeyError, ValueError, TypeError, AttributeError):
            return {"error": "response"}
    return {"error": "no_report"}


if __name__ == "__main__":
    snapshot = capture(os.environ["TARGET"])
    if os.environ["TARGET"] == "pro":
        snapshot["installs"] = (statistics(dt.datetime.now(ZoneInfo("Europe/Madrid")).date())
                                if os.environ.get("STATS_TOKEN") else {"error": "identity"})
    with open("play-report.json", "x", encoding="utf-8") as out:
        json.dump(snapshot, out, sort_keys=True)
    if not isinstance(snapshot["tracks"]["internal"], list) or not snapshot["tracks"]["internal"]:
        raise SystemExit("Internal track unconfirmed")
