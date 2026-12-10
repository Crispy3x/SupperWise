#!/usr/bin/env python3
"""Ridgeline Ops in App Store Connect, through Apple's official API. Run from the TestFlight GitHub workflow (actions store-check, store-setup, store-submit).

  python3 tools/asc/ridgeline_store.py check    Read only. Reports what is ready and what is missing.
  python3 tools/asc/ridgeline_store.py setup    Fills in the listing from ridgeline_listing.json: app name, subtitle,
                                                 categories, privacy and support links, version 3.0.0 text, screenshots,
                                                 review notes, free price, and the 6 subscriptions with a 14-day trial.
                                                 Safe to re-run: anything already right is left alone.
  python3 tools/asc/ridgeline_store.py submit   Attaches the newest processed 3.0.0 build and sends the version and the
                                                 subscriptions to App Review. Refuses if the privacy or support page is
                                                 not online, or anything required is missing.

Not possible through Apple's API, so done by hand in App Store Connect: App Privacy answers, the Paid Apps agreement
(banking and tax), and the export-compliance answer if Apple asks for one.

Needs ASC_KEY_ID, ASC_ISSUER_ID, ASC_KEY_P8. Optional: REVIEW_FIRST_NAME, REVIEW_LAST_NAME, REVIEW_PHONE, REVIEW_EMAIL
(the person App Review contacts; otherwise fill them in by hand under App Review Information).
"""
import hashlib, json, os, sys, time
MODE = sys.argv[1] if len(sys.argv) > 1 else "check"
sys.argv = sys.argv[:1]
HERE = os.path.dirname(os.path.abspath(__file__))
_src = open(os.path.join(HERE, "asc_setup.py")).read()
exec(_src[:_src.index("# 1. Bundle ID and capabilities")])   # call(), all_pages(), step(), token(); also imports requests

ROOT = os.path.dirname(os.path.dirname(HERE))
L = json.load(open(os.path.join(HERE, "ridgeline_listing.json")))
SHOTS = os.path.join(ROOT, "App", "store", "iphone")          # 1290 x 2796 JPEG or PNG, sorted by file name, at most 10
REVIEW_SHOT = os.path.join(ROOT, "App", "store", "paywall.jpg")
DESCRIPTION = "\n".join(L["description"])
NOTES = "\n".join(L["reviewNotes"])
problems, done = [], []


def rel(type_, id_):
    return {"data": {"type": type_, "id": id_}}


def try_call(*a, **k):
    try:
        return call(*a, **k)
    except RuntimeError as e:
        return {"_error": str(e)}


def upload(create_path, type_, rel_name, rel_type, rel_id, path):
    data = open(path, "rb").read()
    res = call("POST", create_path, {"data": {"type": type_, "attributes": {"fileName": os.path.basename(path), "fileSize": len(data)},
               "relationships": {rel_name: rel(rel_type, rel_id)}}})["data"]
    for op in res["attributes"]["uploadOperations"]:
        chunk = data[op["offset"]:op["offset"] + op["length"]]
        requests.request(op["method"], op["url"], data=chunk, timeout=120,
                         headers={h["name"]: h["value"] for h in op.get("requestHeaders", [])}).raise_for_status()
    call("PATCH", f"{create_path}/{res['id']}", {"data": {"type": type_, "id": res["id"],
         "attributes": {"uploaded": True, "sourceFileChecksum": hashlib.md5(data).hexdigest()}}})


# ---------- the app, its editable app info and version ----------
step("App record")
apps = call("GET", "/v1/apps", params={"filter[bundleId]": BUNDLE_ID}).get("data", [])
if not apps:
    print(f"::error::No app with bundle ID {BUNDLE_ID} in App Store Connect."); sys.exit(1)
app = apps[0]; APP = app["id"]
print(f"{app['attributes']['name']} ({BUNDLE_ID})")

infos = all_pages(f"/v1/apps/{APP}/appInfos")
EDITABLE = {"PREPARE_FOR_SUBMISSION", "DEVELOPER_REJECTED", "REJECTED", "METADATA_REJECTED", "WAITING_FOR_REVIEW", "INVALID_BINARY"}
info = next((i for i in infos if i["attributes"].get("appStoreState") in EDITABLE or i["attributes"].get("state") in
             {"PREPARE_FOR_SUBMISSION", "DEVELOPER_REJECTED", "REJECTED", "WAITING_FOR_REVIEW"}), infos[0] if infos else None)

versions = all_pages(f"/v1/apps/{APP}/appStoreVersions", {"filter[platform]": "IOS"})
live = [v for v in versions if v["attributes"]["appStoreState"] == "READY_FOR_SALE"]
version = next((v for v in versions if v["attributes"]["appStoreState"] in EDITABLE), None)
if live:
    print(f"::warning::Version {live[0]['attributes']['versionString']} is live on the App Store. Ridgeline Ops replaces it for everyone.")

if MODE == "setup" and not version:
    version = call("POST", "/v1/appStoreVersions", {"data": {"type": "appStoreVersions", "attributes": {
        "platform": "IOS", "versionString": L["version"], "releaseType": L["releaseType"], "copyright": L["copyright"]},
        "relationships": {"app": rel("apps", APP)}}})["data"]
    print(f"created version {L['version']}")
if version:
    print(f"version {version['attributes']['versionString']}: {version['attributes']['appStoreState']}")
    if MODE == "setup":
        a = version["attributes"]
        want = {"versionString": L["version"], "releaseType": L["releaseType"], "copyright": L["copyright"]}
        diff = {k: v for k, v in want.items() if a.get(k) != v}
        if diff:
            call("PATCH", f"/v1/appStoreVersions/{version['id']}", {"data": {"type": "appStoreVersions", "id": version["id"], "attributes": diff}})
            print(f"set {', '.join(diff)}")
else:
    problems.append(f"No editable app version. Run the workflow with 'setup' first.")

# ---------- name, subtitle, privacy link, categories, age rating ----------
step("App information")
if info:
    locs = all_pages(f"/v1/appInfos/{info['id']}/appInfoLocalizations")
    loc = next((l for l in locs if l["attributes"]["locale"] == "en-US"), locs[0] if locs else None)
    want = {"name": L["name"], "subtitle": L["subtitle"], "privacyPolicyUrl": L["privacyPolicyUrl"]}
    have = loc["attributes"] if loc else {}
    diff = {k: v for k, v in want.items() if have.get(k) != v}
    if not diff:
        done.append("name, subtitle and privacy link")
    elif MODE == "setup" and loc:
        r = try_call("PATCH", f"/v1/appInfoLocalizations/{loc['id']}", {"data": {"type": "appInfoLocalizations", "id": loc["id"], "attributes": diff}})
        if "_error" in r:
            problems.append(f"Couldn't set {', '.join(diff)}: {r['_error'][:300]}  (if the name is taken, pick another in ridgeline_listing.json)")
        else:
            done.append(f"set {', '.join(diff)}")
    else:
        problems.append(f"App information needs: {', '.join(f'{k}={v!r}' for k, v in diff.items())}")

    cats = {}
    for key in ("primaryCategory", "secondaryCategory"):
        d = try_call("GET", f"/v1/appInfos/{info['id']}/{key}")
        cats[key] = (d.get("data") or {}).get("id") if "_error" not in d else None
    if cats.get("primaryCategory") == L["primaryCategory"] and cats.get("secondaryCategory") == L["secondaryCategory"]:
        done.append("categories")
    elif MODE == "setup":
        r = try_call("PATCH", f"/v1/appInfos/{info['id']}", {"data": {"type": "appInfos", "id": info["id"], "relationships": {
            "primaryCategory": rel("appCategories", L["primaryCategory"]), "secondaryCategory": rel("appCategories", L["secondaryCategory"])}}})
        (problems.append(f"categories: {r['_error'][:300]}") if "_error" in r else done.append("set categories Business and Productivity"))
    else:
        problems.append(f"Categories are {cats}, should be Business / Productivity")

    # Age rating: no objectionable content, so every answer is the lowest. Apple adds questions over time; anything it
    # doesn't recognise is skipped and listed, and is then answered by hand.
    ar = try_call("GET", f"/v1/appInfos/{info['id']}/ageRatingDeclaration")
    decl = ar.get("data") if "_error" not in ar else None
    if decl and MODE == "setup":
        a = decl["attributes"]
        answers = {k: ("NONE" if isinstance(v, str) or v is None else False) for k, v in a.items()
                   if k not in {"kidsAgeBand", "ageRatingOverride", "ageRatingOverrideV2", "koreaAgeRatingOverride", "developerAgeRatingInfoUrl"}}
        skipped = []
        for k, v in answers.items():
            if a.get(k) == v: continue
            r = try_call("PATCH", f"/v1/ageRatingDeclarations/{decl['id']}", {"data": {"type": "ageRatingDeclarations", "id": decl["id"], "attributes": {k: v}}})
            if "_error" in r: skipped.append(k)
        done.append("age rating answered (all 'none')" + (f"; answer by hand: {', '.join(skipped)}" if skipped else ""))
    elif not decl:
        problems.append("Age rating: couldn't read it; answer it by hand under App Information")

# content rights: no third-party content
if app["attributes"].get("contentRightsDeclaration") != "DOES_NOT_USE_THIRD_PARTY_CONTENT":
    if MODE == "setup":
        r = try_call("PATCH", f"/v1/apps/{APP}", {"data": {"type": "apps", "id": APP, "attributes": {"contentRightsDeclaration": "DOES_NOT_USE_THIRD_PARTY_CONTENT"}}})
        (problems.append(f"content rights: {r['_error'][:200]}") if "_error" in r else done.append("content rights declared"))
    else:
        problems.append("Content rights declaration not set")

# ---------- price: free ----------
step("Price")
sched = try_call("GET", f"/v1/apps/{APP}/appPriceSchedule")
if "_error" not in sched and sched.get("data"):
    done.append("price schedule exists (check it is Free)")
elif MODE == "setup":
    pts = all_pages(f"/v1/apps/{APP}/appPricePoints", {"filter[territory]": "USA"})
    free = next((p for p in pts if float(p["attributes"]["customerPrice"]) == 0), None)
    if free:
        r = try_call("POST", "/v1/appPriceSchedules", {
            "data": {"type": "appPriceSchedules", "relationships": {"app": rel("apps", APP), "baseTerritory": rel("territories", "USA"),
                     "manualPrices": {"data": [{"type": "appPrices", "id": "${price1}"}]}}},
            "included": [{"type": "appPrices", "id": "${price1}", "attributes": {"startDate": None},
                          "relationships": {"appPricePoint": rel("appPricePoints", free["id"])}}]})
        (problems.append(f"price: {r['_error'][:300]}") if "_error" in r else done.append("price set to Free"))
else:
    problems.append("No price set (Pricing and Availability): run setup, or set Free by hand")
avail = try_call("GET", f"/v1/apps/{APP}/appAvailabilityV2")
if "_error" in avail or not avail.get("data"):
    problems.append("Availability (countries) isn't set: App Store Connect > Pricing and Availability > choose countries")

# ---------- version text, screenshots, review details ----------
if version:
    step(f"Version {L['version']} listing")
    vlocs = all_pages(f"/v1/appStoreVersions/{version['id']}/appStoreVersionLocalizations")
    vloc = next((l for l in vlocs if l["attributes"]["locale"] == "en-US"), vlocs[0] if vlocs else None)
    want = {"description": DESCRIPTION, "keywords": L["keywords"], "promotionalText": L["promotionalText"],
            "supportUrl": L["supportUrl"], "marketingUrl": L["marketingUrl"]}
    have = vloc["attributes"] if vloc else {}
    diff = {k: v for k, v in want.items() if (have.get(k) or "") != v}
    if not diff:
        done.append("description, keywords and links")
    elif MODE == "setup":
        if vloc:
            r = try_call("PATCH", f"/v1/appStoreVersionLocalizations/{vloc['id']}", {"data": {"type": "appStoreVersionLocalizations", "id": vloc["id"], "attributes": diff}})
        else:
            r = try_call("POST", "/v1/appStoreVersionLocalizations", {"data": {"type": "appStoreVersionLocalizations",
                "attributes": dict(want, locale="en-US"), "relationships": {"appStoreVersion": rel("appStoreVersions", version["id"])}}})
            if "_error" not in r: vloc = r["data"]
        (problems.append(f"listing text: {r['_error'][:300]}") if isinstance(r, dict) and "_error" in r else done.append(f"set {', '.join(diff)}"))
    else:
        problems.append(f"Listing text differs from ridgeline_listing.json: {', '.join(diff)}")

    # Screenshots: one iPhone set (1290 x 2796 is accepted for the 6.9-inch display).
    files = sorted(f for f in os.listdir(SHOTS) if f.lower().endswith((".jpg", ".jpeg", ".png")))[:10] if os.path.isdir(SHOTS) else []
    if vloc and vloc.get("id"):
        sets = all_pages(f"/v1/appStoreVersionLocalizations/{vloc['id']}/appScreenshotSets")
        iphone = next((s for s in sets if s["attributes"]["screenshotDisplayType"] in ("APP_IPHONE_67", "APP_IPHONE_69")), None)
        shots = all_pages(f"/v1/appScreenshotSets/{iphone['id']}/appScreenshots") if iphone else []
        names = [(s["attributes"].get("fileName"), s["attributes"].get("sourceFileChecksum")) for s in shots]
        wanted = [(f, hashlib.md5(open(os.path.join(SHOTS, f), "rb").read()).hexdigest()) for f in files]
        if files and names == wanted:
            done.append(f"{len(files)} iPhone screenshots")
        elif MODE == "setup" and files:
            if not iphone:
                iphone = call("POST", "/v1/appScreenshotSets", {"data": {"type": "appScreenshotSets", "attributes": {"screenshotDisplayType": "APP_IPHONE_67"},
                              "relationships": {"appStoreVersionLocalization": rel("appStoreVersionLocalizations", vloc["id"])}}})["data"]
            for s in shots:
                call("DELETE", f"/v1/appScreenshots/{s['id']}")
            for f in files:
                upload("/v1/appScreenshots", "appScreenshots", "appScreenshotSet", "appScreenshotSets", iphone["id"], os.path.join(SHOTS, f))
                print(f"uploaded {f}")
            done.append(f"uploaded {len(files)} iPhone screenshots")
        elif not files:
            problems.append(f"No screenshots in {os.path.relpath(SHOTS, ROOT)}")
        else:
            problems.append(f"Screenshots in App Store Connect ({len(shots)}) differ from {os.path.relpath(SHOTS, ROOT)} ({len(files)})")

    step("App Review information")
    rd = try_call("GET", f"/v1/appStoreVersions/{version['id']}/appStoreReviewDetail")
    detail = rd.get("data") if "_error" not in rd else None
    contact = {k: os.environ.get(e, "") for k, e in [("contactFirstName", "REVIEW_FIRST_NAME"), ("contactLastName", "REVIEW_LAST_NAME"),
                                                       ("contactPhone", "REVIEW_PHONE"), ("contactEmail", "REVIEW_EMAIL")]}
    contact = {k: v for k, v in contact.items() if v}
    want = dict(contact, notes=NOTES, demoAccountRequired=False)
    if MODE == "setup":
        if detail:
            diff = {k: v for k, v in want.items() if detail["attributes"].get(k) != v}
            if diff:
                r = try_call("PATCH", f"/v1/appStoreReviewDetails/{detail['id']}", {"data": {"type": "appStoreReviewDetails", "id": detail["id"], "attributes": diff}})
                (problems.append(f"review details: {r['_error'][:300]}") if "_error" in r else done.append("review notes set"))
        else:
            r = try_call("POST", "/v1/appStoreReviewDetails", {"data": {"type": "appStoreReviewDetails", "attributes": want,
                         "relationships": {"appStoreVersion": rel("appStoreVersions", version["id"])}}})
            (problems.append(f"review details: {r['_error'][:300]}") if "_error" in r else done.append("review notes set"))
        rd = try_call("GET", f"/v1/appStoreVersions/{version['id']}/appStoreReviewDetail"); detail = rd.get("data") if "_error" not in rd else None
    a = (detail or {}).get("attributes", {})
    missing = [n for n, k in [("first name", "contactFirstName"), ("last name", "contactLastName"), ("phone", "contactPhone"), ("email", "contactEmail")] if not a.get(k)]
    if missing:
        problems.append(f"App Review contact is missing {', '.join(missing)}: fill it in under App Review Information")

# ---------- subscriptions ----------
step("Subscriptions")
groups = all_pages(f"/v1/apps/{APP}/subscriptionGroups")
others = [g["attributes"]["referenceName"] for g in groups if g["attributes"]["referenceName"] != L["subscriptionGroup"]]
if others:
    print(f"note: other subscription groups on this app are left alone and are NOT submitted: {', '.join(others)}")
group = next((g for g in groups if g["attributes"]["referenceName"] == L["subscriptionGroup"]), None)
if not group and MODE == "setup":
    group = call("POST", "/v1/subscriptionGroups", {"data": {"type": "subscriptionGroups", "attributes": {"referenceName": L["subscriptionGroup"]},
                 "relationships": {"app": rel("apps", APP)}}})["data"]
    call("POST", "/v1/subscriptionGroupLocalizations", {"data": {"type": "subscriptionGroupLocalizations",
         "attributes": {"name": L["subscriptionGroup"], "locale": "en-US"}, "relationships": {"subscriptionGroup": rel("subscriptionGroups", group["id"])}}})
    print("created the group")
subs = {}
if group:
    subs = {s["attributes"]["productId"]: s for s in all_pages(f"/v1/subscriptionGroups/{group['id']}/subscriptions")}
    territories = [t["id"] for t in all_pages("/v1/territories")] if MODE == "setup" else []
    for p in L["subscriptions"]:
        sub = subs.get(p["productId"])
        if not sub and MODE != "setup":
            problems.append(f"{p['productId']} doesn't exist yet"); continue
        if not sub:
            sub = call("POST", "/v1/subscriptions", {"data": {"type": "subscriptions", "attributes": {
                "name": p["name"], "productId": p["productId"], "subscriptionPeriod": p["period"], "groupLevel": p["level"],
                "familySharable": False, "reviewNote": L["subscriptionReviewNote"]},
                "relationships": {"group": rel("subscriptionGroups", group["id"])}}})["data"]
            subs[p["productId"]] = sub; print(f"{p['productId']}: created")
        sid = sub["id"]
        if MODE != "setup":
            print(f"{p['productId']}: {sub['attributes'].get('state')}"); continue
        print(f"\n-- {p['productId']} ${p['usd']}")
        if not any(l["attributes"]["locale"] == "en-US" for l in all_pages(f"/v1/subscriptions/{sid}/subscriptionLocalizations")):
            call("POST", "/v1/subscriptionLocalizations", {"data": {"type": "subscriptionLocalizations",
                 "attributes": {"name": p["display"], "locale": "en-US", "description": p["description"]},
                 "relationships": {"subscription": rel("subscriptions", sid)}}}); print("name and description set")
        r = try_call("POST", "/v1/subscriptionAvailabilities", {"data": {"type": "subscriptionAvailabilities", "attributes": {"availableInNewTerritories": True},
                     "relationships": {"subscription": rel("subscriptions", sid), "availableTerritories": {"data": [{"type": "territories", "id": t} for t in territories]}}}})
        if "_error" in r and "409" not in r["_error"]: print(f"availability: {r['_error'][:200]}")
        current = all_pages(f"/v1/subscriptions/{sid}/prices")
        if len(current) >= len(territories) - 5:
            print(f"prices already set in {len(current)} territories")
        else:
            points = all_pages(f"/v1/subscriptions/{sid}/pricePoints", {"filter[territory]": "USA"})
            best = min(points, key=lambda x: abs(float(x["attributes"]["customerPrice"]) - float(p["usd"])))
            print(f"US price point {best['attributes']['customerPrice']}")
            eq = all_pages(f"/v1/subscriptionPricePoints/{best['id']}/equalizations")
            n = 0
            for pp in [best] + eq:
                r = try_call("POST", "/v1/subscriptionPrices", {"data": {"type": "subscriptionPrices", "attributes": {"preserveCurrentPrice": False},
                             "relationships": {"subscription": rel("subscriptions", sid), "subscriptionPricePoint": rel("subscriptionPricePoints", pp["id"])}}})
                if "_error" not in r: n += 1
            print(f"priced in {n} territories")
        if all_pages(f"/v1/subscriptions/{sid}/introductoryOffers"):
            print("free trial already set")
        else:
            n = 0
            for t in territories:
                r = try_call("POST", "/v1/subscriptionIntroductoryOffers", {"data": {"type": "subscriptionIntroductoryOffers",
                             "attributes": {"duration": L["trial"], "offerMode": "FREE_TRIAL", "numberOfPeriods": 1},
                             "relationships": {"subscription": rel("subscriptions", sid), "territory": rel("territories", t)}}})
                if "_error" in r:
                    if n == 0: print(f"trial: {r['_error'][:200]}"); break
                else:
                    n += 1
            print(f"14-day free trial in {n} territories")
        have = try_call("GET", f"/v1/subscriptions/{sid}/appStoreReviewScreenshot")
        old = have.get("data") if "_error" not in have else None
        new_sum = hashlib.md5(open(REVIEW_SHOT, "rb").read()).hexdigest() if os.path.exists(REVIEW_SHOT) else None
        if old and old["attributes"].get("sourceFileChecksum") == new_sum:
            print("review screenshot already attached")
        elif old and new_sum:
            call("DELETE", f"/v1/subscriptionAppStoreReviewScreenshots/{old['id']}")
            upload("/v1/subscriptionAppStoreReviewScreenshots", "subscriptionAppStoreReviewScreenshots", "subscription", "subscriptions", sid, REVIEW_SHOT)
            print("review screenshot replaced")
        elif os.path.exists(REVIEW_SHOT):
            upload("/v1/subscriptionAppStoreReviewScreenshots", "subscriptionAppStoreReviewScreenshots", "subscription", "subscriptions", sid, REVIEW_SHOT)
            print("review screenshot attached")
        else:
            problems.append(f"{p['productId']}: no review screenshot ({os.path.relpath(REVIEW_SHOT, ROOT)} is missing)")
    if MODE == "setup":
        subs = {s["attributes"]["productId"]: s for s in all_pages(f"/v1/subscriptionGroups/{group['id']}/subscriptions")}
    states = {pid: s["attributes"].get("state") for pid, s in subs.items() if pid in {p["productId"] for p in L["subscriptions"]}}
    bad = {k: v for k, v in states.items() if v not in ("READY_TO_SUBMIT", "WAITING_FOR_REVIEW", "IN_REVIEW", "APPROVED")}
    (problems.append(f"Subscriptions not ready to submit: {bad} (MISSING_METADATA usually means the Paid Apps agreement or a price is missing)")
     if bad else done.append("6 subscriptions ready"))
elif MODE != "setup":
    problems.append(f"No '{L['subscriptionGroup']}' subscription group yet: run setup")

# ---------- build ----------
step("Build")
builds = call("GET", "/v1/builds", params={"filter[app]": APP, "filter[preReleaseVersion.version]": L["version"],
                                           "sort": "-uploadedDate", "limit": 5}).get("data", [])
for b in builds:
    bd = try_call("GET", f"/v1/builds/{b['id']}/buildBetaDetail")
    ba = (bd.get("data") or {}).get("attributes", {}) if "_error" not in bd else {}
    gr = try_call("GET", f"/v1/builds/{b['id']}/betaGroups")
    names = [g["attributes"].get("name") for g in gr.get("data", [])] if "_error" not in gr else []
    print(f"build {b['attributes']['version']}: processing {b['attributes']['processingState']}, "
          f"TestFlight internal {ba.get('internalBuildState')}, external {ba.get('externalBuildState')}, groups {names}")
for g in all_pages(f"/v1/apps/{APP}/betaGroups"):
    ga = g["attributes"]
    print(f"tester group '{ga.get('name')}': internal {ga.get('isInternalGroup')}, gets every build {ga.get('hasAccessToAllBuilds')}")
valid = [b for b in builds if b["attributes"]["processingState"] == "VALID" and not b["attributes"].get("expired")]
build = valid[0] if valid else None
if build:
    print(f"newest processed build: {build['attributes']['version']} uploaded {build['attributes']['uploadedDate']}")
    if build["attributes"].get("usesNonExemptEncryption") is None:
        problems.append("Export compliance isn't answered for the build (should come from Info.plist)")
else:
    problems.append(f"No processed {L['version']} build yet: say 'push build' to upload one")

# ---------- submit ----------
if MODE == "submit":
    step("Pages App Review opens")
    for url in (L["privacyPolicyUrl"], L["supportUrl"], L["marketingUrl"]):
        try:
            code = requests.get(url, timeout=20, allow_redirects=True).status_code
        except Exception as e:
            code = str(e)[:80]
        print(f"{url}: {code}")
        if code != 200:
            problems.append(f"{url} isn't online ({code}). Deploy the website first: App Review opens it.")
    if not problems and version and build:
        cur = try_call("GET", f"/v1/appStoreVersions/{version['id']}/build")
        if ((cur.get("data") or {}).get("id") if "_error" not in cur else None) != build["id"]:
            call("PATCH", f"/v1/appStoreVersions/{version['id']}/relationships/build", rel("builds", build["id"]))
            print(f"attached build {build['attributes']['version']}")
        sub = call("POST", "/v1/reviewSubmissions", {"data": {"type": "reviewSubmissions", "attributes": {"platform": "IOS"},
                   "relationships": {"app": rel("apps", APP)}}})["data"]
        call("POST", "/v1/reviewSubmissionItems", {"data": {"type": "reviewSubmissionItems",
             "relationships": {"reviewSubmission": rel("reviewSubmissions", sub["id"]), "appStoreVersion": rel("appStoreVersions", version["id"])}}})
        for pid, s in subs.items():
            if pid in {p["productId"] for p in L["subscriptions"]} and s["attributes"].get("state") == "READY_TO_SUBMIT":
                r = try_call("POST", "/v1/subscriptionSubmissions", {"data": {"type": "subscriptionSubmissions",
                             "relationships": {"subscription": rel("subscriptions", s["id"])}}})
                print(f"{pid}: {'added to the review' if '_error' not in r else r['_error'][:200]}")
        call("PATCH", f"/v1/reviewSubmissions/{sub['id']}", {"data": {"type": "reviewSubmissions", "id": sub["id"], "attributes": {"submitted": True}}})
        done.append(f"SUBMITTED Ridgeline Ops {L['version']} (build {build['attributes']['version']}) for App Review. Release is manual: "
                    "after approval it waits until you press Release in App Store Connect.")

step("Summary")
for d in done: print(f"  ok    {d}")
for p in problems: print(f"  TODO  {p}")
print("  HAND  App Privacy answers (App Store Connect > App Privacy): see tools/asc/APP_PRIVACY.md")
print("  HAND  Paid Apps agreement, banking and tax (Business > Agreements) — subscriptions can't be sold without it")
if problems and MODE == "submit":
    print("::error::Not submitted. Fix the TODO lines and run 'submit' again."); sys.exit(1)
