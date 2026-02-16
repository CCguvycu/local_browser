#!/usr/bin/env python3
from __future__ import annotations

"""
LOCAL-ONLY PRIVATE SEARCH BROWSER — search-first, no telemetry, no cloud.
Unified search bar: URL or query → real search results.

================================================================================
1. HIGH-LEVEL ARCHITECTURE (TEXT DIAGRAM)
================================================================================

    ┌─────────────────────────────────────────────────────────────────────────┐
    │         PRIVATE SEARCH BROWSER — local only, direct connection           │
    ├─────────────────────────────────────────────────────────────────────────┤
    │  ┌─────────────────┐  ┌──────────────┐  ┌─────────────────────────────┐ │
    │  │ Unified search  │  │ Local config │  │ Request interceptor          │ │
    │  │ (search or URL) │  │ (JSON)      │  │ • Block telemetry/crash/     │ │
    │  │ Enter only      │  │             │  │   updaters • DNT • no ref   │ │
    │  └────────┬────────┘  └──────┬──────┘  └──────────────┬───────────────┘ │
    │           ▼                  ▼                        ▼                  │
    │  ┌────────────────────────────────────────────────────────────────────┐ │
    │  │ SEARCH ROUTING: URL → strip tracking → load; else → search engine   │ │
    │  │ (DuckDuckGo HTML / SearXNG / custom). Real search results.          │ │
    │  └────────────────────────────────────┬───────────────────────────────┘ │
    │                                       ▼                                  │
    │  ┌────────────────────────────────────────────────────────────────────┐ │
    │  │ QtWebEngine • Per-tab isolation • WebRTC/QUIC off                   │ │
    │  └────────────────────────────────────┬───────────────────────────────┘ │
    │                                       ▼                                  │
    │  ┌────────────────────────────────────────────────────────────────────┐ │
    │  │ Storage: local only, one-click wipe. No accounts, no sync.          │ │
    │  └────────────────────────────────────────────────────────────────────┘ │
    └─────────────────────────────────────────────────────────────────────────┘

================================================================================
2. TECH STACK
================================================================================
  • Python 3.8+
  • PyQt6, PyQt6-WebEngine (Chromium), PyQt6-Svg (logo; optional)
  • Config: local JSON (no YAML dep to keep one-file)
  • Logo: bundled SVG/PNG next to script or embedded; no remote load.
  • No CDN fonts, no remote JS, no third-party SDKs.

================================================================================
3. SEARCH ROUTING LOGIC (PSEUDO-CODE)
================================================================================
  on_user_press_enter():
      raw = trim(address_bar_text)
      if raw is empty: return
      url = strip_tracking_params(raw)   // utm_*, fbclid, gclid, etc.
      if is_likely_url(url):
          navigate(url)
      else:
          query = url   // treat as natural-language search
          template = config.search_engine_url   // e.g. "https://html.duckduckgo.com/html/?q={q}"
          search_url = template.replace("{q}", percent_encode(query))
          navigate(search_url)
  // No requests before Enter. No auto-suggest from network.

================================================================================
4. PRIVACY SAFEGUARDS (ENFORCED IN CODE)
================================================================================
  • Telemetry/tracking domains blocked in interceptor; tracking query params
    stripped before navigation and in interceptor.
  • WebRTC disabled; DNS prefetch and speculative connections disabled.
  • Per-tab isolation by default (no shared cookies/storage).
  • Referrer minimized (Strict-Origin-When-Cross-Origin or no-referrer where set).
  • DNT: 1 on requests.
  • All storage local; one-click wipe; no cloud, no sync, no optional telemetry.
  • Logo/assets: local or embedded only; no branding call-home.

================================================================================
5. LOGO ASSET HANDLING
================================================================================
  • Stored: (1) same directory as this script: logo.svg or logo.png; or
    (2) embedded fallback SVG in LOGO_SVG constant.
  • Load order: script_dir/logo.png → script_dir/logo.svg → embedded LOGO_SVG.
  • Used for: splash screen, new-tab page (inline in HTML), app window icon.
  • No remote fetch; no branding network calls.
"""

__version__ = "1.0.0"

import argparse
import json
import os
import random
import re
import socket
import sys
from pathlib import Path
from urllib.parse import quote_plus, urlparse, parse_qs, urlencode, urlunparse

# Optional: allow running without PyQt6 for config dump only
try:
    from PyQt6.QtCore import QUrl, QByteArray  # pyright: ignore[reportMissingImports]
    from PyQt6.QtNetwork import QNetworkProxy  # pyright: ignore[reportMissingImports]
    from PyQt6.QtWidgets import (  # pyright: ignore[reportMissingImports]
        QApplication,
        QMainWindow,
        QLineEdit,
        QLabel,
        QToolBar,
        QStatusBar,
        QMessageBox,
        QFileDialog,
        QTabWidget,
        QWidget,
        QVBoxLayout,
        QMenu,
        QInputDialog,
    )
    from PyQt6.QtWebEngineCore import (  # pyright: ignore[reportMissingImports]
        QWebEngineProfile,
        QWebEnginePage,
        QWebEngineSettings,
        QWebEngineUrlRequestInterceptor,
        QWebEngineUrlRequestInfo,
    )
    from PyQt6.QtWebEngineWidgets import QWebEngineView  # pyright: ignore[reportMissingImports]
    from PyQt6.QtGui import QAction, QIcon, QCursor, QPixmap, QPainter, QColor  # pyright: ignore[reportMissingImports]
    from PyQt6.QtCore import Qt, QTimer  # pyright: ignore[reportMissingImports]
    HAS_WEBENGINE = True
    try:
        from PyQt6.QtSvg import QSvgRenderer  # pyright: ignore[reportMissingImports]
        from PyQt6.QtCore import QByteArray  # pyright: ignore[reportMissingImports]
        _HAS_SVG = True
    except ImportError:
        _HAS_SVG = False
except ImportError:
    HAS_WEBENGINE = False
try:
    _HAS_SVG
except NameError:
    _HAS_SVG = False

# -----------------------------------------------------------------------------
# TRACKING PARAMS — Stripped from URLs (fail closed)
# -----------------------------------------------------------------------------
TRACKING_PARAM_PATTERN = re.compile(
    r"^("
    r"utm_[a-z_]*|fbclid|gclid|gclsrc|dclid|msclkid|mc_[a-z_]*|gbraid|wbraid|"
    r"_ga|_gac|_gid|_gl|_gac_[a-z0-9_]*|ref_src|ref_url|ocid|trk|trkCampaign|_ke|oly_[a-z_]*|"
    r"igshid|twclid|li_fat_id|yclid|_openstat|bn_referrer|ref|campaign|source|content|term|medium|"
    r"wt_mc_o|pk_[a-z_]*|piwik_[a-z_]*|mtm_[a-z_]*|_hsq|_hstc|_hsenc|_hsmi|"
    r"hsa_[a-z_]*|sc_[a-z_]*|mkt_tok|mkt_unsub|ss_email_id|_email|mc_[a-z_]*|"
    r"vero_[a-z_]*|kl_[a-z_]*|_kx_[a-z_]*|spm|spmid|_branch|clickid|affiliate|aff_[a-z_]*"
    r")$",
    re.I,
)

def strip_tracking_params(url_str: str) -> str:
    if not url_str or "?" not in url_str:
        return url_str.strip()
    try:
        parsed = urlparse(url_str)
        query = parse_qs(parsed.query, keep_blank_values=False)
        filtered = {k: v for k, v in query.items() if not TRACKING_PARAM_PATTERN.match(k)}
        new_query = urlencode(filtered, doseq=True)
        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            new_query if filtered else "",
            parsed.fragment,
        )).rstrip("?&")
    except Exception:
        return url_str.strip()


def is_likely_url(raw: str) -> bool:
    s = raw.strip()
    if not s:
        return False
    s_lower = s.lower()
    if s_lower.startswith(("http://", "https://")):
        return True
    if " " in s or "\n" in s:
        return False
    if ".:" in s or s.count(".") >= 2:
        pass
    if re.match(r"^[a-z0-9][-a-z0-9]*\.[a-z]{2,}(/.*)?$", s_lower):
        return True
    if re.match(r"^localhost(:\d+)?(/.*)?$", s_lower):
        return True
    if re.match(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}(:\d+)?(/.*)?$", s):
        return True
    return False


def build_search_url(template: str, query: str) -> str:
    q = query.strip()
    encoded = quote_plus(q)
    return template.replace("{q}", encoded).replace("%7Bq%7D", encoded)


# Destination param names used by ad/tracking redirects (extract and go here instead of blocking)
REDIRECT_DEST_PARAMS = ("ds_dest_url", "url", "redirect", "dest", "target", "redir", "goto", "link", "destination", "next", "return", "redirect_url")

def is_blocked_host(url_str: str, blocked_suffixes: list) -> bool:
    try:
        parsed = urlparse(url_str)
        host = (parsed.netloc or "").lower().split(":")[0]
    except Exception:
        host = url_str.lower()
    if host.endswith(".onion") or host in ("127.0.0.1", "localhost", "::1"):
        return False
    for suffix in blocked_suffixes:
        if suffix in host:
            return True
    return False


def extract_redirect_destination(url_str: str, blocked_suffixes: list) -> str | None:
    """If url_str is a blocked tracker URL with a destination param, return the clean destination URL; else None."""
    if not is_blocked_host(url_str, blocked_suffixes):
        return None
    try:
        parsed = urlparse(url_str)
        query = parse_qs(parsed.query, keep_blank_values=False)
        for param in REDIRECT_DEST_PARAMS:
            if param in query and query[param]:
                raw_dest = query[param][0]
                if raw_dest and ("http://" in raw_dest.lower() or "https://" in raw_dest.lower()):
                    return strip_tracking_params(raw_dest)
    except Exception:
        pass
    return None


# -----------------------------------------------------------------------------
# EXAMPLE CONFIG DEFAULTS — LOCAL-ONLY + SEARCH BEHAVIOUR
# -----------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "storage_path": None,
    "block_third_party_tracking": True,
    "block_ads": True,
    "allow_all_websites": True,
    "allow_subresources_same_origin_only": False,
    "search_engine_url": "https://html.duckduckgo.com/html/?q={q}&kp=-2",
    "search_engine_name": "DuckDuckGo HTML",
    "disable_webrtc": True,
    "disable_dns_prefetch": True,
    "disable_speculative_connections": True,
    "blocked_host_suffixes": [
        "telemetry.",
        "analytics.",
        "metrics.",
        "crashlytics",
        "sentry.io",
        "google-analytics.com",
        "googletagmanager.com",
        "doubleclick.net",
        "facebook.com/tr",
        "connect.facebook.net",
        "scorecardresearch.com",
        "hotjar.com",
        "mixpanel.com",
        "amplitude.com",
        "segment.io",
        "segment.com",
        "newrelic.com",
        "nr-data.net",
        "omtrdc.net",
        "2o7.net",
        "everesttech.net",
        "beacon.",
        "phoninghome.",
        "update-check.",
        "ocsp.",
        "clarity.ms",
        "mouseflow.com",
        "fullstory.com",
        "luckyorange.com",
        "crazyegg.com",
        "optimizely.com",
        "launchdarkly.com",
        "datadoghq.com",
        "rollbar.com",
        "bugsnag.com",
        "app-measurement.com",
        "googleadservices.com",
        "googlesyndication.com",
        "adservice.",
        "adsystem.",
        "adnxs.com",
        "criteo.net",
        "outbrain.com",
        "taboola.com",
        "mgid.com",
        "onesignal.com",
        "pusher.com",
        "fingerprint",
        "fpjs.io",
        "ipinfo.io",
        "ip-api.com",
        "abstractapi.com",
        "crash-report",
        "crashlytics.com",
        "backtrace.io",
        "auto-update",
        "updater.",
        "software-update",
        "update.software",
        "ocsp.",
        "ctldl.windowsupdate.com",
        "watson.",
        "feedback.",
        "report-uri",
        "braze.com",
        "appsflyer.com",
        "adjust.com",
        "branch.io",
        "mixpanel.com",
        "heapanalytics.com",
        "heap.io",
        "posthog.com",
        "intercom.io",
        "intercom.com",
        "drift.com",
        "liveramp.com",
        "bluekai.com",
        "exelator.com",
        "demdex.net",
        "audience.media.net",
        "tracking.",
        "track.",
        "collect.",
        "pixel.",
        "tag.",
        "trck.",
    ],
    "ad_blocker_suffixes": [
        "pagead2.googlesyndication.com",
        "tpc.googlesyndication.com",
        "partner.googleadservices.com",
        "adservice.google.",
        "ads.pubmatic.com",
        "adsrvr.org",
        "adform.net",
        "adform.com",
        "adnxs.com",
        "adsymptotic.com",
        "advertising.com",
        "criteo.com",
        "criteo.net",
        "doubleverify.com",
        "exelator.com",
        "contextweb.com",
        "lijit.com",
        "rlcdn.com",
        "casalemedia.com",
        "chartbeat.com",
        "scorecardresearch.com",
        "quantserve.com",
        "2mdn.net",
        "googlesyndication.com",
        "moatads.com",
        "ads-twitter.com",
        "ads.youtube.com",
        "amazon-adsystem.com",
        "advertising.yahoo.com",
        "ads.linkedin.com",
        "ads.reddit.com",
        "ads.tiktok.com",
        "ads.roblox.com",
        "adcolony.com",
        "vungle.com",
        "inmobi.com",
        "tapjoy.com",
        "media.net",
        "openx.net",
        "rubiconproject.com",
        "spotxchange.com",
        "adroll.com",
        "outbrain.com",
        "taboola.com",
        "mgid.com",
        "revcontent.com",
        "content.ad",
        "zemanta.com",
        "advertising.com",
        "adblade.com",
        "adiquity.com",
        "adserver.",
        "adserverplus",
        "adtech.",
        "adtrue.com",
        "advertising.",
        "adsystem.",
        "adzerk.net",
        "bidswitch.net",
        "brightcom.com",
        "bidgear.com",
        "33across.com",
        "smartadserver.com",
        "sovrn.com",
        "teads.tv",
        "triplelift.com",
        "yieldmo.com",
        "zedo.com",
        "primis.tech",
        "sharethrough.com",
        "undertone.com",
        "improvedigital.com",
        "gumgum.com",
        "rhythmone.com",
        "connatix.com",
        "ads.snapchat.com",
        "ads.pinterest.com",
        "advertising.apple.com",
        "ads-api.twitter.com",
        "aax.amazon-adsystem.com",
        "aax-us-east.amazon-adsystem.com",
        "fls.amazon-adsystem.com",
        "rcm.amazon-adsystem.com",
        "ads-twitter.com",
        "ads-api.twitter.com",
        "analytics.twitter.com",
        "platform.twitter.com/widgets",
        "syndication.twitter.com",
        "video-ads.twimg.com",
        "ads.facebook.com",
        "an.facebook.com",
        "pixel.facebook.com",
        "connect.facebook.net",
        "static.ads-twitter.com",
        "ads-api.twitter.com",
        "ads.linkedin.com",
        "snap.licdn.com",
        "px.ads.linkedin.com",
        "t.co",
        "ad.doubleclick.net",
        "securepubads.g.doubleclick.net",
        "static.doubleclick.net",
        "cm.g.doubleclick.net",
        "googleads.g.doubleclick.net",
        "fundingchoicesmessages.google.com",
        "pagead2.googlesyndication.com",
        "tpc.googlesyndication.com",
        "adservice.google.com",
        "googleadservices.com",
        "googlesyndication.com",
        "imasdk.googleapis.com",
        "video-ad-stats.googlesyndication.com",
        "bid.g.doubleclick.net",
        "ads.nexus.bing.com",
        "bat.bing.com",
        "c.msn.com/c.gif",
        "ads.microsoft.com",
        "r3.innovid.com",
        "cdn.innovid.com",
        "stickyadstv.com",
        "jwpltx.com",
        "spotx.tv",
        "spotxchange.com",
        "springserve.com",
        "bidder.criteo.com",
        "dynamic.criteo.com",
        "static.criteo.net",
        "dis.criteo.com",
        "pubmatic.com",
        "ads.pubmatic.com",
        "image2.pubmatic.com",
        "hbopenbid.pubmatic.com",
        "openbid.pubmatic.com",
        "gumgum.com",
        "postrelease.com",
        "outbrain.com",
        "widgets.outbrain.com",
        "log.outbrain.com",
        "taboola.com",
        "trc.taboola.com",
        "images.taboola.com",
        "mgid.com",
        "jsc.mgid.com",
        "revcontent.com",
        "trends.revcontent.com",
        "serve.revcontent.com",
        "lentainform.com",
        "content.ad",
        "adnxs.com",
        "ads.adnxs.com",
        "ib.adnxs.com",
        "prebid.adnxs.com",
        "advertising.com",
        "ads.advertising.com",
        "turn.com",
        "ads.turn.com",
        "video.unrulymedia.com",
        "contextweb.com",
        "lijit.com",
        "sovrn.com",
        "sbx.pagesjaunes.fr",
        "adnxs.net",
        "casalemedia.com",
        "rtb.casalemedia.com",
        "adsrvr.org",
        "tid.tiad.adsrvr.org",
        "adform.net",
        "adform.com",
        "track.adform.net",
        "adformdsp.net",
        "adroll.com",
        "d.adroll.com",
        "adroll.replicate.com",
        "demdex.net",
        "everesttech.net",
        "pixel.everesttech.net",
        "amazon-adsystem.com",
        "assoc-amazon.com",
        "ws-na.amazon-adsystem.com",
        "wms.assoc-amazon.com",
        "adzerk.net",
        "static.adzerk.net",
        "engine.adzerk.net",
        "ezoic.com",
        "go.ezoic.net",
        "carbonads.com",
        "cdn.carbonads.com",
        "srv.carbonads.com",
        "mediavine.com",
        "scripts.mediavine.com",
        "adthrive.com",
        "srv.adthrive.com",
        "monetizer101.com",
        "ad-generation.jp",
        "genieessp.com",
        "smile-wanted.com",
        "ad-stir.com",
        "microad.jp",
        "microad.net",
        "nend.net",
        "i-mobile.co.jp",
        "imobile.socdm.com",
        "liveramp.com",
        "rlcdn.com",
        "ads.rlcdn.com",
        "bluekai.com",
        "stags.bluekai.com",
        "krxd.net",
        "exelator.com",
        "eyeota.net",
        "tapad.com",
        "adsrvr.org",
        "tid.adsrvr.org",
        "adgrx.com",
        "bid.rubiconproject.com",
        "fastlane.rubiconproject.com",
        "token.rubiconproject.com",
        "ads.undertone.com",
        "smartadserver.com",
        "diff.smartadserver.com",
        "widgets.smartadserver.com",
        "creatives.smartadserver.com",
        "sync.smartadserver.com",
        "inmobi.com",
        "api.inmobi.com",
        "config.inmobi.com",
        "analytics.inmobi.com",
        "unibots.in",
        "media.net",
        "contextual.media.net",
        "publisher.media.net",
        "adcolony.com",
        "adsrvr.org",
        "vungle.com",
        "ads.vungle.com",
        "tapjoy.com",
        "ws.tapjoy.com",
        "placements.tapjoy.com",
        "impact.com",
        "tracking.impact.com",
        "impactradius.com",
        "cj.com",
        "commission-junction.com",
        "anrdoezrs.net",
        "emjcd.com",
        "shareasale.com",
        "shareasale.com",
        "tkqlhce.com",
        "dpbolvw.net",
        "affiliate-program.amazon",
        "adnxs.com",
        "l.facebook.com",
        "b.scorecardresearch.com",
        "sb.scorecardresearch.com",
        "criteo.net",
        "dis.criteo.net",
        "ads.roblox.com",
        "tracking.roblox.com",
        "ads.reddit.com",
        "events.reddit.com",
        "pixel.reddit.com",
        "ads.tiktok.com",
        "analytics.tiktok.com",
        "ib.tiktok.com",
        "ads.youtube.com",
        "doubleclick.net",
        "adclick.g.doubleclick.net",
        "ad-emea.doubleclick.net",
        "stats.g.doubleclick.net",
        "ads.leovegas.com",
        "ads.bet365.com",
        "ads.williamhill.com",
        "adserver.betfair.com",
        "prebid.org",
        "cdn.prebid.org",
        "adsymptotic.com",
        "advertising.yahoo.com",
        "us.adserver.yahoo.com",
        "analytics.yahoo.com",
        "ads.yahoo.com",
        "adinterax.com",
        "adrelevance.com",
        "adition.com",
        "deploy.static.akamaized.net",
        "adnxs.net",
        "advertising.",
        "adserver.",
        "adsystem.",
        "adservice.",
        "ad-tech.",
        "adtech.",
        "adtag.",
        "adtrace.",
        "affiliate.",
        "tracking.",
        "tracker.",
        "pixel.",
        "beacon.",
        "analytics.",
        "metrics.",
        "telemetry.",
    ],
    "chromium_args": [
        "disable-webrtc",
        "disable-webrtc-hw-encoding",
        "disable-webrtc-hw-decoding",
        "disable-quic",
        "dns-prefetch-disable",
        "disable-preconnect",
        "disable-background-networking",
        "disable-default-apps",
        "disable-sync",
        "disable-translate",
        "no-first-run",
        "no-default-browser-check",
        "metrics-recording-only",
        "no-pings",
        "disable-geolocation",
        "disable-features=MediaRouter,TranslateUI",
        "disable-notifications",
        "disable-speech-api",
        "disable-background-timer-throttling",
        "disable-hang-monitor",
        "disable-client-side-phishing-detection",
        "disable-component-update",
        "disable-domain-reliability",
        "disable-print-preview",
        "no-report-upload",
        "enable-features=NetworkServiceInProcess",
        "autoplay-policy=no-user-gesture-required",
        "ignore-gpu-blocklist",
    ],
    "send_dnt_header": True,
    "strip_referrer": True,
    "user_agent_override": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "per_tab_isolated_storage": True,
    "history_max_entries": 500,
    "home_page": "local",
    "local_search_override": None,
    "allow_insecure_media": True,
    "use_software_video_decode": False,
    "clear_cookies_on_exit": True,
    "resist_fingerprinting": True,
    "block_third_party_cookies": True,
    "https_only_mode": True,
    "send_gpc_header": True,
    "disable_javascript": False,
    "enable_tor": False,
    "dns_over_https": True,
    "auto_delete_cookies_on_tab_close": True,
    "randomize_user_agent": False,
}

def _secure_file_permissions(path: Path) -> None:
    """Restrict file/dir to current user only (Unix). No-op on Windows."""
    try:
        if sys.platform != "win32" and path.exists():
            if path.is_file():
                path.chmod(0o600)
            elif path.is_dir():
                path.chmod(0o700)
    except OSError:
        pass


def save_config(config: dict, config_path: Path = None) -> None:
    path = config_path or get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _secure_file_permissions(path.parent)
    out = dict(DEFAULT_CONFIG)
    for k, v in config.items():
        if k in DEFAULT_CONFIG:
            out[k] = v
    fd = None
    try:
        if sys.platform != "win32":
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(fd, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=2)
        else:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=2)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    _secure_file_permissions(path)


def get_config_path() -> Path:
    base = Path(os.environ.get("LOCAL_BROWSER_CONFIG", os.path.expanduser("~")))
    base = base.resolve()
    return base / ".local_browser" / "config.json"


def load_config(config_path_override: str = None) -> dict:
    path = Path(config_path_override) if config_path_override else get_config_path()
    cfg = dict(DEFAULT_CONFIG)
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            for k, v in loaded.items():
                if k in cfg:
                    cfg[k] = v
        except (json.JSONDecodeError, OSError):
            pass
    return cfg


def get_effective_blocked_suffixes(config: dict) -> list:
    """Return merged list of blocked hosts: always block trackers when block_third_party_tracking;
    add ad blocker list when block_ads is True."""
    base = []
    if config.get("block_third_party_tracking", True):
        base = list(config.get("blocked_host_suffixes", []))
    elif not config.get("allow_all_websites"):
        base = list(config.get("blocked_host_suffixes", []))
    if config.get("block_ads", True):
        base = base + config.get("ad_blocker_suffixes", [])
    return base


def ensure_storage_dir(cfg: dict) -> Path:
    raw = cfg.get("storage_path")
    if raw:
        p = Path(raw).expanduser().resolve()
    else:
        p = Path(os.path.expanduser("~")).resolve() / ".local_browser" / "storage"
    p.mkdir(parents=True, exist_ok=True)
    _secure_file_permissions(p)
    return p


WELCOME_DONE_FLAG = ".welcome_shown"


def is_first_run(storage_path: Path) -> bool:
    return not (storage_path / WELCOME_DONE_FLAG).exists()


def mark_welcome_done(storage_path: Path) -> None:
    try:
        (storage_path / WELCOME_DONE_FLAG).touch()
    except OSError:
        pass


def _chrome_profile_path() -> Path | None:
    """Return Chrome Default profile path, or None if not found."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    else:
        base = Path.home() / ".config" / "google-chrome"
    default_profile = base / "Default"
    if default_profile.exists():
        return default_profile
    return None


def _flatten_chrome_bookmarks(node: dict, out: list) -> None:
    """Recursively extract url+title from Chrome bookmark tree into out."""
    if not isinstance(node, dict):
        return
    if node.get("url"):
        title = (node.get("name") or node.get("title") or "").strip() or node.get("url", "")
        out.append({"url": node["url"], "title": title})
    for child in node.get("children") or []:
        _flatten_chrome_bookmarks(child, out)


def import_chrome_bookmarks(profile_path: Path) -> list[dict]:
    """Read Chrome Bookmarks file; return list of {url, title}."""
    path = profile_path / "Bookmarks"
    if not path.exists():
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return []
    out: list[dict] = []
    roots = data.get("roots") or {}
    for key in ("bookmark_bar", "other", "synced"):
        node = roots.get(key)
        if node:
            _flatten_chrome_bookmarks(node, out)
    return out


def import_chrome_history(profile_path: Path, max_entries: int = 500) -> list[dict]:
    """Read Chrome History SQLite; return list of {url, title} (newest first)."""
    path = profile_path / "History"
    if not path.exists():
        return []
    try:
        import sqlite3
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        cur = conn.execute(
            "SELECT url, title FROM urls ORDER BY last_visit_time DESC LIMIT ?",
            (max_entries * 2,),
        )
        seen = set()
        out = []
        for url, title in cur:
            if not url or url in seen:
                continue
            seen.add(url)
            out.append({"url": url, "title": (title or "").strip() or url})
            if len(out) >= max_entries:
                break
        conn.close()
        return out
    except Exception:
        return []


def load_json_file(path: Path, default: list | dict) -> list | dict:
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def save_json_file(path: Path, data: list | dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _secure_file_permissions(path.parent)
    fd = None
    try:
        if sys.platform != "win32":
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        else:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    _secure_file_permissions(path)


def _check_tor_running() -> int | None:
    """Probe localhost for a running Tor SOCKS5 port. Returns port or None."""
    for port in (9050, 9150):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.5)
            s.connect(("127.0.0.1", port))
            s.close()
            return port
        except OSError:
            pass
    return None


_RANDOM_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.5; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (X11; Linux x86_64; rv:126.0) Gecko/20100101 Firefox/126.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
]


# -----------------------------------------------------------------------------
# BUNDLED LOGO — Embedded SVG (no remote load). Used: splash, new tab, app icon.
# -----------------------------------------------------------------------------
LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <defs>
    <filter id="glow">
      <feGaussianBlur stdDeviation="1.5" result="blur"/>
      <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
    <filter id="glowStrong">
      <feGaussianBlur stdDeviation="2.5" result="blur"/>
      <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
    <linearGradient id="shieldGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#00f0ff" stop-opacity="0.2"/>
      <stop offset="100%" stop-color="#0a0a0f" stop-opacity="0.05"/>
    </linearGradient>
  </defs>
  <!-- Shield body -->
  <path d="M32 4 L54 14 L54 30 Q54 48 32 60 Q10 48 10 30 L10 14 Z"
        fill="url(#shieldGrad)" stroke="#00f0ff" stroke-width="1.8" stroke-linejoin="round" filter="url(#glow)"/>
  <!-- Inner shield outline -->
  <path d="M32 10 L49 18 L49 30 Q49 44 32 54 Q15 44 15 30 L15 18 Z"
        fill="none" stroke="#00f0ff" stroke-width="0.6" stroke-opacity="0.35" stroke-linejoin="round"/>
  <!-- Eye outer -->
  <ellipse cx="32" cy="30" rx="14" ry="9" fill="none" stroke="#00f0ff" stroke-width="1.4" filter="url(#glow)"/>
  <!-- Iris -->
  <circle cx="32" cy="30" r="5.5" fill="none" stroke="#ff2d95" stroke-width="1.3" filter="url(#glowStrong)"/>
  <!-- Pupil -->
  <circle cx="32" cy="30" r="2" fill="#00f0ff" filter="url(#glowStrong)"/>
  <!-- Scan line -->
  <line x1="18" y1="30" x2="46" y2="30" stroke="#00f0ff" stroke-width="0.5" stroke-opacity="0.3" stroke-dasharray="1.5 2"/>
  <!-- Circuit traces - left -->
  <path d="M14 38 L10 38 M10 38 L10 42 L6 42" stroke="#00f0ff" stroke-width="0.8" stroke-opacity="0.4" stroke-linecap="round" filter="url(#glow)"/>
  <circle cx="6" cy="42" r="1" fill="#00f0ff" fill-opacity="0.5"/>
  <path d="M14 24 L8 24 L8 20" stroke="#00f0ff" stroke-width="0.8" stroke-opacity="0.4" stroke-linecap="round" filter="url(#glow)"/>
  <circle cx="8" cy="20" r="1" fill="#ff2d95" fill-opacity="0.5"/>
  <!-- Circuit traces - right -->
  <path d="M50 38 L54 38 M54 38 L54 42 L58 42" stroke="#00f0ff" stroke-width="0.8" stroke-opacity="0.4" stroke-linecap="round" filter="url(#glow)"/>
  <circle cx="58" cy="42" r="1" fill="#00f0ff" fill-opacity="0.5"/>
  <path d="M50 24 L56 24 L56 20" stroke="#00f0ff" stroke-width="0.8" stroke-opacity="0.4" stroke-linecap="round" filter="url(#glow)"/>
  <circle cx="56" cy="20" r="1" fill="#ff2d95" fill-opacity="0.5"/>
  <!-- Top accent dot -->
  <circle cx="32" cy="7" r="1.2" fill="#00f0ff" filter="url(#glowStrong)"/>
</svg>"""


def _script_dir() -> Path:
    return Path(__file__).resolve().parent


def _path_inside_storage(candidate: Path, storage_path: Path) -> bool:
    """True if candidate is inside storage_path (for local file safety)."""
    try:
        candidate = candidate.resolve()
        storage = storage_path.resolve()
        return candidate == storage or str(candidate).startswith(str(storage) + os.sep)
    except (OSError, RuntimeError):
        return False


def get_logo_path() -> Path | None:
    d = _script_dir()
    for name in ("logo.png", "logo.svg"):
        p = d / name
        if p.exists():
            return p
    return None


def get_logo_data_uri() -> str:
    path = get_logo_path()
    if path and path.suffix.lower() == ".svg":
        try:
            data = path.read_bytes()
            b64 = __import__("base64").b64encode(data).decode("ascii")
            return f"data:image/svg+xml;base64,{b64}"
        except Exception:
            pass
    if path and path.suffix.lower() == ".png":
        try:
            data = path.read_bytes()
            b64 = __import__("base64").b64encode(data).decode("ascii")
            return f"data:image/png;base64,{b64}"
        except Exception:
            pass
    b64 = __import__("base64").b64encode(LOGO_SVG.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def get_app_icon():
    if not HAS_WEBENGINE:
        return None
    path = get_logo_path()
    if path:
        icon = QIcon(str(path))
        if not icon.isNull():
            return icon
    if _HAS_SVG:
        try:
            renderer = QSvgRenderer(QByteArray(LOGO_SVG.encode("utf-8")))
            pm = QPixmap(64, 64)
            pm.fill(QColor(0, 0, 0, 0))
            painter = QPainter(pm)
            renderer.render(painter)
            painter.end()
            icon = QIcon(pm)
            return icon
        except Exception:
            pass
    return None


# -----------------------------------------------------------------------------
# CANVAS / WEBGL FINGERPRINT PROTECTION — inject noise into readback APIs
# -----------------------------------------------------------------------------
FINGERPRINT_PROTECTION_JS = """
(function() {
    if (window.__fpProtectionApplied) return;
    window.__fpProtectionApplied = true;
    // Deterministic noise seed from origin so results are consistent per-site
    var seed = 0;
    var origin = window.location.origin || '';
    for (var i = 0; i < origin.length; i++) {
        seed = ((seed << 5) - seed + origin.charCodeAt(i)) | 0;
    }
    function pseudoRandom() {
        seed = (seed * 16807 + 0) % 2147483647;
        return (seed & 0xFF);
    }
    // Canvas: add subtle noise to toDataURL and toBlob
    var origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function() {
        try {
            var ctx = this.getContext('2d');
            if (ctx) {
                var imgData = ctx.getImageData(0, 0, Math.min(this.width, 4), Math.min(this.height, 4));
                for (var j = 0; j < imgData.data.length; j += 4) {
                    imgData.data[j] = (imgData.data[j] + (pseudoRandom() % 3 - 1)) & 0xFF;
                }
                ctx.putImageData(imgData, 0, 0);
            }
        } catch(e) {}
        return origToDataURL.apply(this, arguments);
    };
    var origToBlob = HTMLCanvasElement.prototype.toBlob;
    if (origToBlob) {
        HTMLCanvasElement.prototype.toBlob = function(cb) {
            try {
                var ctx = this.getContext('2d');
                if (ctx) {
                    var imgData = ctx.getImageData(0, 0, Math.min(this.width, 4), Math.min(this.height, 4));
                    for (var j = 0; j < imgData.data.length; j += 4) {
                        imgData.data[j] = (imgData.data[j] + (pseudoRandom() % 3 - 1)) & 0xFF;
                    }
                    ctx.putImageData(imgData, 0, 0);
                }
            } catch(e) {}
            return origToBlob.apply(this, arguments);
        };
    }
    // WebGL: add noise to readPixels
    var webglProtos = [
        typeof WebGLRenderingContext !== 'undefined' ? WebGLRenderingContext.prototype : null,
        typeof WebGL2RenderingContext !== 'undefined' ? WebGL2RenderingContext.prototype : null
    ];
    webglProtos.forEach(function(proto) {
        if (!proto || !proto.readPixels) return;
        var origReadPixels = proto.readPixels;
        proto.readPixels = function() {
            origReadPixels.apply(this, arguments);
            var pixels = arguments[6];
            if (pixels && pixels.length) {
                var len = Math.min(pixels.length, 16);
                for (var j = 0; j < len; j++) {
                    pixels[j] = (pixels[j] + (pseudoRandom() % 3 - 1)) & 0xFF;
                }
            }
        };
    });
})();
"""


# Dark neon/cyberpunk stylesheet (no remote assets)
DARK_STYLESHEET = """
    QMainWindow, QWidget { background-color: #0a0a0f; color: #e0e0e8; }
    QToolBar {
        background-color: #0d0d14;
        border: none;
        border-bottom: 1px solid rgba(0, 240, 255, 0.25);
        padding: 4px;
        spacing: 4px;
        color: #e0e0e8;
    }
    QToolBar QToolButton {
        color: #b0b8c0;
        background: transparent;
        border: 1px solid transparent;
        padding: 6px 10px;
        border-radius: 4px;
    }
    QToolBar QToolButton:hover {
        background-color: rgba(0, 240, 255, 0.08);
        border: 1px solid rgba(0, 240, 255, 0.3);
        color: #00f0ff;
    }
    QToolBar QLineEdit {
        background-color: #0e0e18;
        color: #e0e0e8;
        border: 1px solid rgba(0, 240, 255, 0.2);
        border-radius: 4px;
        padding: 6px 10px;
        min-width: 280px;
        font-family: Consolas, 'Courier New', monospace;
        selection-background-color: rgba(0, 240, 255, 0.25);
    }
    QToolBar QLineEdit:focus {
        border: 1px solid rgba(0, 240, 255, 0.6);
        background-color: #0c0c16;
    }
    QTabWidget::pane { background-color: #0a0a0f; border: none; }
    QTabBar::tab {
        background-color: #0d0d14;
        color: #707888;
        padding: 8px 16px;
        margin-right: 2px;
        border-bottom: 2px solid transparent;
    }
    QTabBar::tab:selected {
        background-color: #111118;
        color: #00f0ff;
        border-bottom: 2px solid #00f0ff;
    }
    QTabBar::tab:hover:!selected {
        background-color: #111118;
        color: #b0b8c0;
        border-bottom: 2px solid rgba(0, 240, 255, 0.3);
    }
    QStatusBar {
        background-color: #0d0d14;
        color: #505868;
        border-top: 1px solid rgba(0, 240, 255, 0.15);
    }
    QMenu {
        background-color: #0d0d14;
        color: #e0e0e8;
        border: 1px solid rgba(0, 240, 255, 0.25);
    }
    QMenu::item { color: #b0b8c0; padding: 6px 24px; }
    QMenu::item:selected {
        background-color: rgba(0, 240, 255, 0.1);
        color: #00f0ff;
    }
    QMenu::separator { height: 1px; background-color: rgba(0, 240, 255, 0.15); }
"""


# Local new-tab page: neon cyberpunk, privacy-focused. Logo bundled (data URI).
START_PAGE_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>PHANTOM</title>
<meta name="color-scheme" content="dark">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  * { box-sizing: border-box; }
  body {
    font-family: "Segoe UI", system-ui, -apple-system, BlinkMacSystemFont, sans-serif;
    margin: 0;
    min-height: 100vh;
    background: #06060a;
    background-image:
      radial-gradient(ellipse 120% 80% at 50% -20%, rgba(0, 240, 255, 0.08), transparent 50%),
      linear-gradient(rgba(0, 240, 255, 0.04) 1px, transparent 1px),
      linear-gradient(90deg, rgba(0, 240, 255, 0.04) 1px, transparent 1px);
    background-size: 100% 100%, 36px 36px, 36px 36px;
    color: #e2e4ec;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 2.5rem 1.5rem;
  }
  .wrap {
    max-width: 600px;
    width: 100%;
    text-align: center;
    animation: wrapIn 0.6s ease-out;
  }
  @keyframes wrapIn {
    from { opacity: 0; transform: translateY(12px); }
    to { opacity: 1; transform: translateY(0); }
  }
  .divider {
    height: 1px;
    background: linear-gradient(90deg, transparent, rgba(0, 240, 255, 0.25), transparent);
    margin: 1.25rem 0;
    box-shadow: 0 0 8px rgba(0, 240, 255, 0.1);
  }
  .one-liner {
    font-size: 0.85rem;
    color: rgba(0, 240, 255, 0.45);
    margin: 0.75rem 0;
    font-style: italic;
  }
  .links-head {
    font-size: 0.75rem;
    color: rgba(0, 240, 255, 0.55);
    margin: 1rem 0 0.5rem;
    font-weight: 600;
    letter-spacing: 0.12em;
    text-transform: uppercase;
  }
  .links-head:first-of-type { margin-top: 0; }
  .logo {
    width: 88px;
    height: 88px;
    margin-bottom: 1.5rem;
    opacity: 0.98;
    filter: drop-shadow(0 0 16px rgba(0, 240, 255, 0.5)) drop-shadow(0 0 40px rgba(0, 240, 255, 0.2));
    transition: filter 0.3s ease;
  }
  .logo:hover {
    filter: drop-shadow(0 0 20px rgba(0, 240, 255, 0.6)) drop-shadow(0 0 50px rgba(0, 240, 255, 0.25));
  }
  h1 {
    font-size: 1.9rem;
    font-weight: 700;
    color: #fff;
    margin: 0 0 0.5rem;
    letter-spacing: -0.03em;
    text-shadow:
      0 0 24px rgba(0, 240, 255, 0.4),
      0 0 48px rgba(0, 240, 255, 0.15),
      0 2px 4px rgba(0, 0, 0, 0.3);
    letter-spacing: 0.02em;
  }
  .tagline {
    color: rgba(0, 240, 255, 0.6);
    font-size: 1rem;
    line-height: 1.55;
    margin-bottom: 1.5rem;
    text-shadow: 0 0 20px rgba(0, 240, 255, 0.1);
  }
  .card {
    background: rgba(10, 12, 18, 0.85);
    border: 1px solid rgba(0, 240, 255, 0.18);
    border-radius: 14px;
    padding: 1.25rem 1.5rem;
    margin-bottom: 1.75rem;
    text-align: left;
    box-shadow:
      0 4px 24px rgba(0, 0, 0, 0.25),
      0 0 0 1px rgba(0, 240, 255, 0.06),
      inset 0 1px 0 rgba(255, 255, 255, 0.02);
    backdrop-filter: blur(8px);
    transition: border-color 0.25s ease, box-shadow 0.25s ease, transform 0.25s ease;
  }
  .card:hover {
    border-color: rgba(0, 240, 255, 0.28);
    box-shadow:
      0 8px 32px rgba(0, 0, 0, 0.3),
      0 0 20px rgba(0, 240, 255, 0.08),
      inset 0 1px 0 rgba(255, 255, 255, 0.03);
    transform: translateY(-1px);
  }
  .card p {
    color: #9098a8;
    font-size: 0.9rem;
    margin: 0;
    line-height: 1.55;
  }
  .card strong { color: #00f0ff; font-weight: 600; text-shadow: 0 0 12px rgba(0, 240, 255, 0.2); }
  .card code { font-size: 0.85em; background: rgba(0, 240, 255, 0.1); padding: 0.2em 0.5em; border-radius: 6px; color: #a0a8b8; border: 1px solid rgba(0, 240, 255, 0.1); }
  .links {
    display: flex;
    flex-wrap: wrap;
    gap: 0.65rem;
    justify-content: center;
    margin-top: 0.5rem;
  }
  .links a {
    display: inline-block;
    padding: 0.55rem 1rem;
    background: rgba(0, 240, 255, 0.04);
    color: #00f0ff;
    text-decoration: none;
    border-radius: 999px;
    font-size: 0.875rem;
    font-weight: 500;
    border: 1px solid rgba(0, 240, 255, 0.22);
    transition: all 0.22s ease;
    box-shadow: 0 0 0 0 rgba(0, 240, 255, 0);
  }
  .links a:hover {
    background: rgba(0, 240, 255, 0.12);
    border-color: rgba(0, 240, 255, 0.5);
    color: #fff;
    box-shadow: 0 0 18px rgba(0, 240, 255, 0.25), inset 0 0 12px rgba(0, 240, 255, 0.06);
    transform: translateY(-2px);
  }
  .privacy-strip {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem 0.75rem;
    justify-content: center;
    margin-bottom: 1.5rem;
  }
  .privacy-strip span {
    white-space: nowrap;
    font-size: 0.75rem;
    padding: 0.35rem 0.75rem;
    background: rgba(0, 240, 255, 0.06);
    border: 1px solid rgba(0, 240, 255, 0.15);
    border-radius: 999px;
    color: rgba(0, 240, 255, 0.7);
    letter-spacing: 0.02em;
  }
  .privacy-strip span:first-child::before { content: ""; }
  .card h3 {
    font-size: 0.95rem;
    color: #00f0ff;
    margin: 0 0 0.5rem;
    font-weight: 600;
    text-shadow: 0 0 14px rgba(0, 240, 255, 0.25);
    letter-spacing: 0.02em;
  }
  .card ul {
    margin: 0;
    padding-left: 1.2rem;
    color: #9098a8;
    font-size: 0.9rem;
    line-height: 1.6;
  }
  .card li { margin-bottom: 0.3rem; }
  .card-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 1rem;
    margin-bottom: 1.75rem;
  }
  @media (max-width: 420px) { .card-grid { grid-template-columns: 1fr; } }
  .card-grid .card { margin-bottom: 0; }
  .card-grid-3 {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 1rem;
    margin-bottom: 1.75rem;
  }
  @media (max-width: 500px) { .card-grid-3 { grid-template-columns: 1fr; } }
  .card-grid-3 .card { margin-bottom: 0; }
  .foot {
    margin-top: 1.5rem;
    padding-top: 1rem;
    font-size: 0.72rem;
    color: rgba(0, 240, 255, 0.3);
    border-top: 1px solid rgba(0, 240, 255, 0.08);
    letter-spacing: 0.03em;
  }
</style></head><body>
<div class="wrap">
  <img class="logo" src="{logo_data_uri}" alt=""/>
  <h1>PHANTOM</h1>
  <p class="tagline">Leave no trace. No telemetry. No footprint. Search or enter a URL above.</p>
  <div class="privacy-strip">
    <span>No telemetry</span><span>No sync</span><span>DNT on</span><span>Storage local only</span><span>Tracking blocked</span>
  </div>
  <div class="card">
    <h3>Your data</h3>
    <p>Bookmarks and history stay on your machine. Use <strong>Clear storage</strong> in the toolbar to wipe cache, cookies, and local data in one click.</p>
  </div>
  <div class="card">
    <h3>How to use</h3>
    <ul>
      <li><strong>URL</strong> — Type or paste an address and press Enter to go there.</li>
      <li><strong>Search</strong> — Type words and press Enter; you’ll get real search results (e.g. DuckDuckGo).</li>
      <li>Nothing is sent until you press Enter. No suggestions, no preload.</li>
    </ul>
  </div>
  <div class="card-grid">
    <div class="card">
      <h3>Features</h3>
      <ul>
        <li>Per-tab isolation</li>
        <li>Tracking params stripped</li>
        <li>Optional Tor / proxy</li>
        <li>HTTPS-only mode</li>
        <li>Ad blocker &amp; GPC</li>
      </ul>
    </div>
    <div class="card">
      <h3>Tips</h3>
      <ul>
        <li><strong>Home</strong> in the toolbar brings you back here.</li>
        <li><strong>Bookmarks</strong> and <strong>History</strong> in the toolbar — local only.</li>
        <li>Use <strong>Settings</strong> for proxy, DoH, fingerprinting, and more.</li>
      </ul>
    </div>
  </div>
  <div class="card-grid-3">
    <div class="card">
      <h3>What we block</h3>
      <ul>
        <li>Telemetry &amp; crash reporters</li>
        <li>utm_*, fbclid, gclid</li>
        <li>Optional: ads, 3rd‑party cookies</li>
      </ul>
    </div>
    <div class="card">
      <h3>Optional</h3>
      <ul>
        <li>Resist fingerprinting</li>
        <li>DNS-over-HTTPS</li>
        <li>Clear cookies on exit</li>
      </ul>
    </div>
    <div class="card">
      <h3>No account</h3>
      <ul>
        <li>Nothing syncs to the cloud.</li>
        <li>No login. No analytics.</li>
        <li>Run fully offline-capable.</li>
      </ul>
    </div>
  </div>
  <p class="links-head">Search &amp; go</p>
  <div class="links">
    <a href="https://html.duckduckgo.com/html/">DuckDuckGo HTML</a>
    <a href="https://duckduckgo.com/">DuckDuckGo</a>
    <a href="https://www.startpage.com/">Startpage</a>
    <a href="https://www.wikipedia.org/">Wikipedia</a>
    <a href="https://archive.org/">Archive.org</a>
    <a href="https://example.com">Example</a>
  </div>
  <p class="links-head">Privacy &amp; tools</p>
  <div class="links">
    <a href="https://www.eff.org/">EFF</a>
    <a href="https://www.privacyguides.org/">Privacy Guides</a>
    <a href="https://proton.me/">Proton</a>
    <a href="https://tails.net/">Tails</a>
    <a href="https://www.torproject.org/">Tor Project</a>
  </div>
  <div class="divider"></div>
  <p class="links-head">Reference &amp; dev</p>
  <div class="links">
    <a href="https://developer.mozilla.org/">MDN</a>
    <a href="https://wiki.archlinux.org/">Arch Wiki</a>
    <a href="https://github.com/">GitHub</a>
    <a href="https://stackoverflow.com/">Stack Overflow</a>
    <a href="https://docs.python.org/3/">Python docs</a>
  </div>
  <p class="links-head">Read &amp; learn</p>
  <div class="links">
    <a href="https://www.reuters.com/">Reuters</a>
    <a href="https://www.bbc.com/news">BBC News</a>
    <a href="https://www.theguardian.com/">Guardian</a>
    <a href="https://lite.cnn.com/">CNN Lite</a>
  </div>
  <p class="one-liner">Change search engine and proxy in Settings. Hardened mode = same-origin cookies only.</p>
  <p class="foot">PHANTOM — local-only private search browser. No cloud, no account, no trace.</p>
</div>
</body></html>"""


# First-run welcome template (shown only the first time you open the browser).
WELCOME_PAGE_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Welcome — PHANTOM</title>
<meta name="color-scheme" content="dark">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  * { box-sizing: border-box; }
  body {
    font-family: system-ui, -apple-system, sans-serif;
    margin: 0;
    min-height: 100vh;
    background: #0a0a0f;
    background-image:
      linear-gradient(rgba(0, 240, 255, 0.03) 1px, transparent 1px),
      linear-gradient(90deg, rgba(0, 240, 255, 0.03) 1px, transparent 1px);
    background-size: 40px 40px;
    color: #e0e0e8;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 2.5rem 1.5rem;
  }
  .wrap { max-width: 440px; width: 100%; text-align: center; }
  .logo {
    width: 96px;
    height: 96px;
    margin-bottom: 1.5rem;
    opacity: 0.95;
    filter: drop-shadow(0 0 12px rgba(0, 240, 255, 0.4)) drop-shadow(0 0 30px rgba(0, 240, 255, 0.15));
  }
  h1 {
    font-size: 1.75rem;
    font-weight: 600;
    color: #fff;
    margin: 0 0 0.35rem;
    letter-spacing: -0.02em;
    text-shadow: 0 0 20px rgba(0, 240, 255, 0.3), 0 0 40px rgba(0, 240, 255, 0.1);
  }
  .sub { color: rgba(0, 240, 255, 0.5); font-size: 1rem; margin-bottom: 1.75rem; }
  .card {
    background: rgba(13, 13, 20, 0.9);
    border: 1px solid rgba(0, 240, 255, 0.15);
    border-radius: 12px;
    padding: 1.5rem;
    margin-bottom: 1.25rem;
    text-align: left;
    box-shadow: 0 0 15px rgba(0, 240, 255, 0.05), inset 0 0 15px rgba(0, 240, 255, 0.02);
  }
  .card h2 { font-size: 1.05rem; color: #00f0ff; margin: 0 0 0.6rem; font-weight: 600; }
  .card p { color: #808898; font-size: 0.9rem; margin: 0; line-height: 1.55; }
  .btn {
    display: inline-block;
    background: transparent;
    color: #00f0ff;
    padding: 0.65rem 1.35rem;
    border-radius: 8px;
    text-decoration: none;
    font-weight: 500;
    margin-top: 0.75rem;
    border: 1px solid rgba(0, 240, 255, 0.4);
    transition: all 0.2s;
  }
  .btn:hover {
    background: rgba(0, 240, 255, 0.1);
    border-color: #00f0ff;
    box-shadow: 0 0 15px rgba(0, 240, 255, 0.25);
    color: #fff;
  }
  ul { list-style: none; padding: 0; margin: 0; text-align: left; }
  li { color: #808898; font-size: 0.9rem; margin: 0.4rem 0; padding-left: 1.35rem; position: relative; line-height: 1.45; }
  li::before { content: "✓"; color: #00f0ff; font-weight: 700; position: absolute; left: 0; }
</style></head><body>
<div class="wrap">
  <img class="logo" src="{logo_data_uri}" alt=""/>
  <h1>Welcome to PHANTOM</h1>
  <p class="sub">Browse invisible. No telemetry. No cloud. No trace.</p>
  <div class="card">
  <h2>Get started</h2>
  <p>Use the search bar above to search the web or enter any URL. Bookmarks and history are stored only on your machine. When you're ready, click below to continue.</p>
  <a class="btn" href="{start_page_url}">Continue to start page</a>
</div>
<ul>
  <li>Search or type a URL in the bar — no data sent until you press Enter</li>
  <li>Tracking and ad redirects are blocked; you're sent straight to the real site when possible</li>
  <li>Clear storage in the toolbar wipes cache, cookies, and local data in one click</li>
</ul>
</div>
</body></html>"""


# -----------------------------------------------------------------------------
# CUSTOM PAGE — Redirect blocked tracker URLs to their destination when possible
# -----------------------------------------------------------------------------
class PrivateSearchPage(QWebEnginePage if HAS_WEBENGINE else object):
    def __init__(self, profile, blocked_suffixes: list, resist_fingerprinting: bool = False, parent=None):
        super().__init__(profile, parent)
        self._blocked_suffixes = [s.lower() for s in blocked_suffixes]
        self._resist_fingerprinting = resist_fingerprinting
        if self._resist_fingerprinting:
            self.loadFinished.connect(self._inject_fingerprint_protection)

    def set_blocked_suffixes(self, suffixes: list):
        self._blocked_suffixes = [s.lower() for s in suffixes]

    def _inject_fingerprint_protection(self, ok):
        if ok and self._resist_fingerprinting:
            self.runJavaScript(FINGERPRINT_PROTECTION_JS)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if not is_main_frame:
            return True
        url_str = url.toString()
        scheme = (url.scheme() if hasattr(url, "scheme") else "") or (urlparse(url_str).scheme if url_str else "")
        if scheme.lower() in ("file", "data", "about", "qrc"):
            return True
        dest = extract_redirect_destination(url_str, self._blocked_suffixes)
        if dest:
            self.setUrl(QUrl(dest))
            return False
        if is_blocked_host(url_str, self._blocked_suffixes):
            return False
        return True


# -----------------------------------------------------------------------------
# REQUEST INTERCEPTOR — Block telemetry and hidden requests
# -----------------------------------------------------------------------------
class LocalOnlyInterceptor(QWebEngineUrlRequestInterceptor if HAS_WEBENGINE else object):
    def __init__(self, blocked_suffixes: list, same_origin_only: bool, send_dnt: bool = True, strip_referrer: bool = True, send_gpc: bool = True, https_only: bool = True, parent=None):
        if HAS_WEBENGINE:
            super().__init__(parent)
        self.blocked_suffixes = [s.lower() for s in blocked_suffixes]
        self.same_origin_only = same_origin_only
        self.send_dnt = send_dnt
        self.strip_referrer = strip_referrer
        self.send_gpc = send_gpc
        self.https_only = https_only
        self._allowed_origins = set()

    def set_allowed_origin(self, origin: str):
        if origin:
            self._allowed_origins.add(origin.rstrip("/").lower())

    def clear_allowed_origin(self):
        self._allowed_origins.clear()

    def set_hardened(self, on: bool):
        self.same_origin_only = on

    def set_blocked_suffixes(self, suffixes: list):
        self.blocked_suffixes = [s.lower() for s in suffixes]

    def _blocked(self, url_str: str) -> bool:
        try:
            parsed = urlparse(url_str)
            scheme = (parsed.scheme or "").lower()
            if scheme in ("file", "data", "about", "qrc"):
                return False
            host = (parsed.netloc or "").lower().split(":")[0]
        except Exception:
            host = url_str.lower()
        if host.endswith(".onion") or host in ("127.0.0.1", "localhost", "::1"):
            return False
        for suffix in self.blocked_suffixes:
            if suffix in host:
                return True
        if self.same_origin_only and self._allowed_origins:
            try:
                from urllib.parse import urlparse
                parsed = urlparse(url_str)
                req_origin = f"{parsed.scheme}://{parsed.netloc}".lower()
                if req_origin not in self._allowed_origins:
                    return True
            except Exception:
                pass
        return False

    def interceptRequest(self, info):
        if not HAS_WEBENGINE or info is None:
            return
        url = info.requestUrl().toString()
        if self._blocked(url):
            info.block(True)
            return
        # HTTPS-Only: upgrade http:// to https://
        if self.https_only:
            req_url = info.requestUrl()
            if req_url.scheme() == "http" and req_url.host() not in ("127.0.0.1", "localhost", "::1"):
                upgraded = QUrl(url.replace("http://", "https://", 1))
                info.redirect(upgraded)
                return
        if self.send_dnt:
            info.setHttpHeader(b"DNT", b"1")
        if self.send_gpc:
            info.setHttpHeader(b"Sec-GPC", b"1")
        if getattr(self, "strip_referrer", False):
            info.setHttpHeader(b"Referer", b"")


# -----------------------------------------------------------------------------
# MAIN WINDOW — Local UI, no remote assets. Tabs, bookmarks, history.
# -----------------------------------------------------------------------------
class MainWindow(QMainWindow if HAS_WEBENGINE else object):
    def __init__(self, config: dict, storage_path: Path):
        super().__init__()
        self.config = config
        self.storage_path = storage_path
        self.bookmarks_path = storage_path / "bookmarks.json"
        self.history_path = storage_path / "history.json"
        self.max_history = config.get("history_max_entries", 500)
        self.per_tab_isolated = config.get("per_tab_isolated_storage", False)
        _blocked = get_effective_blocked_suffixes(config)
        self.interceptor = LocalOnlyInterceptor(
            _blocked,
            config.get("allow_subresources_same_origin_only", False),
            config.get("send_dnt_header", True),
            config.get("strip_referrer", True),
            config.get("send_gpc_header", True),
            config.get("https_only_mode", True),
        )
        self._tab_id_counter = 0
        self._profiles = {}
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.setCentralWidget(self.tabs)
        self._build_ui()
        self._add_tab()
        self.setWindowTitle("PHANTOM — Ghost the web")
        self.resize(1024, 768)

    def _profile_for_tab(self, tab_id: int):
        if not self.per_tab_isolated:
            if "_shared" not in self._profiles:
                p = QWebEngineProfile("LocalOnlyProfile", self)
                p.setUrlRequestInterceptor(self.interceptor)
                p.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
                p.setCachePath(str(self.storage_path / "cache"))
                p.setPersistentStoragePath(str(self.storage_path / "persistent"))
                p.setDownloadPath(str(self.storage_path / "downloads"))
                if self.config.get("randomize_user_agent"):
                    p.setHttpUserAgent(random.choice(_RANDOM_USER_AGENTS))
                else:
                    ua = self.config.get("user_agent_override")
                    if ua:
                        p.setHttpUserAgent(ua)
                self._apply_profile_settings(p)
                self._profiles["_shared"] = p
            return self._profiles["_shared"]
        if tab_id not in self._profiles:
            name = f"TabProfile_{tab_id}"
            p = QWebEngineProfile(name, self)
            p.setUrlRequestInterceptor(self.interceptor)
            p.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
            base = self.storage_path / "tab_isolated" / str(tab_id)
            base.mkdir(parents=True, exist_ok=True)
            p.setCachePath(str(base / "cache"))
            p.setPersistentStoragePath(str(base / "persistent"))
            p.setDownloadPath(str(self.storage_path / "downloads"))
            if self.config.get("randomize_user_agent"):
                p.setHttpUserAgent(random.choice(_RANDOM_USER_AGENTS))
            elif self.config.get("user_agent_override"):
                p.setHttpUserAgent(self.config["user_agent_override"])
            self._apply_profile_settings(p)
            self._profiles[tab_id] = p
        return self._profiles[tab_id]

    def _apply_profile_settings(self, profile: "QWebEngineProfile"):
        settings = profile.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.DnsPrefetchEnabled, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, not self.config.get("disable_javascript", False))
        allow_insecure = self.config.get("allow_insecure_media", True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.AllowRunningInsecureContent, allow_insecure)
        fullscreen_attr = getattr(QWebEngineSettings.WebAttribute, "FullScreenSupportEnabled", None)
        if fullscreen_attr is not None:
            settings.setAttribute(fullscreen_attr, True)

    def _build_ui(self):
        toolbar = QToolBar()
        self.addToolBar(toolbar)
        back_act = QAction("Back", self)
        back_act.triggered.connect(self._back)
        toolbar.addAction(back_act)
        fwd_act = QAction("Forward", self)
        fwd_act.triggered.connect(self._forward)
        toolbar.addAction(fwd_act)
        reload_act = QAction("Reload", self)
        reload_act.triggered.connect(self._reload)
        toolbar.addAction(reload_act)
        home_act = QAction("Home", self)
        home_act.triggered.connect(self._home)
        toolbar.addAction(home_act)
        toolbar.addSeparator()
        self.url_bar = QLineEdit()
        self.url_bar.setPlaceholderText("Search or enter URL")
        self.url_bar.returnPressed.connect(self._navigate)
        toolbar.addWidget(self.url_bar)
        go_act = QAction("Go", self)
        go_act.triggered.connect(self._navigate)
        toolbar.addAction(go_act)
        toolbar.addSeparator()
        new_tab_act = QAction("New tab", self)
        new_tab_act.triggered.connect(lambda: self._add_tab())
        toolbar.addAction(new_tab_act)
        self._ad_block_toolbar_act = QAction("Block ads", self)
        self._ad_block_toolbar_act.setCheckable(True)
        self._ad_block_toolbar_act.setChecked(bool(self.config.get("block_ads", True)))
        self._ad_block_toolbar_act.setToolTip("Block ads and ad networks (toggle ad blocker)")
        self._ad_block_toolbar_act.triggered.connect(self._toggle_block_ads_toolbar)
        toolbar.addAction(self._ad_block_toolbar_act)
        self.hardened_act = QAction("Hardened (same-origin)", self)
        self.hardened_act.setCheckable(True)
        self.hardened_act.setChecked(bool(self.config.get("allow_subresources_same_origin_only")))
        self.hardened_act.triggered.connect(self._toggle_hardened)
        toolbar.addAction(self.hardened_act)
        bm_act = QAction("Bookmarks", self)
        bm_act.triggered.connect(self._show_bookmarks_menu)
        toolbar.addAction(bm_act)
        hist_act = QAction("History", self)
        hist_act.triggered.connect(self._show_history_menu)
        toolbar.addAction(hist_act)
        clear_act = QAction("Clear storage", self)
        clear_act.triggered.connect(self._clear_storage_confirm)
        toolbar.addAction(clear_act)
        self.setStatusBar(QStatusBar())
        menubar = self.menuBar()
        privacy_menu = menubar.addMenu("Privacy")
        privacy_menu.addAction("Clear cookies now", self._clear_cookies_now)
        self._clear_cookies_on_exit_act = QAction("Clear cookies on exit", self)
        self._clear_cookies_on_exit_act.setCheckable(True)
        self._clear_cookies_on_exit_act.setChecked(bool(self.config.get("clear_cookies_on_exit", True)))
        self._clear_cookies_on_exit_act.triggered.connect(self._toggle_clear_cookies_on_exit)
        privacy_menu.addAction(self._clear_cookies_on_exit_act)
        self._resist_fingerprinting_act = QAction("Resist fingerprinting", self)
        self._resist_fingerprinting_act.setCheckable(True)
        self._resist_fingerprinting_act.setChecked(bool(self.config.get("resist_fingerprinting", True)))
        self._resist_fingerprinting_act.triggered.connect(self._toggle_resist_fingerprinting)
        privacy_menu.addAction(self._resist_fingerprinting_act)
        self._block_third_party_cookies_act = QAction("Block third-party cookies", self)
        self._block_third_party_cookies_act.setCheckable(True)
        self._block_third_party_cookies_act.setChecked(bool(self.config.get("block_third_party_cookies", True)))
        self._block_third_party_cookies_act.triggered.connect(self._toggle_block_third_party_cookies)
        privacy_menu.addAction(self._block_third_party_cookies_act)
        self._block_ads_act = QAction("Ad blocker", self)
        self._block_ads_act.setCheckable(True)
        self._block_ads_act.setChecked(bool(self.config.get("block_ads", True)))
        self._block_ads_act.triggered.connect(self._toggle_block_ads)
        privacy_menu.addAction(self._block_ads_act)
        privacy_menu.addSeparator()
        self._https_only_act = QAction("HTTPS-only mode", self)
        self._https_only_act.setCheckable(True)
        self._https_only_act.setChecked(bool(self.config.get("https_only_mode", True)))
        self._https_only_act.triggered.connect(self._toggle_https_only)
        privacy_menu.addAction(self._https_only_act)
        self._gpc_act = QAction("Global Privacy Control (GPC)", self)
        self._gpc_act.setCheckable(True)
        self._gpc_act.setChecked(bool(self.config.get("send_gpc_header", True)))
        self._gpc_act.triggered.connect(self._toggle_gpc)
        privacy_menu.addAction(self._gpc_act)
        self._disable_js_act = QAction("Disable JavaScript", self)
        self._disable_js_act.setCheckable(True)
        self._disable_js_act.setChecked(bool(self.config.get("disable_javascript", False)))
        self._disable_js_act.triggered.connect(self._toggle_javascript)
        privacy_menu.addAction(self._disable_js_act)
        privacy_menu.addSeparator()
        self._tor_act = QAction("Tor proxy (SOCKS5)", self)
        self._tor_act.setCheckable(True)
        self._tor_act.setChecked(bool(self.config.get("enable_tor", False)))
        self._tor_act.triggered.connect(self._toggle_tor)
        privacy_menu.addAction(self._tor_act)
        privacy_menu.addSeparator()
        self._doh_act = QAction("DNS-over-HTTPS (Cloudflare)", self)
        self._doh_act.setCheckable(True)
        self._doh_act.setChecked(bool(self.config.get("dns_over_https", True)))
        self._doh_act.triggered.connect(self._toggle_doh)
        privacy_menu.addAction(self._doh_act)
        self._auto_delete_cookies_act = QAction("Auto-delete cookies on tab close", self)
        self._auto_delete_cookies_act.setCheckable(True)
        self._auto_delete_cookies_act.setChecked(bool(self.config.get("auto_delete_cookies_on_tab_close", True)))
        self._auto_delete_cookies_act.triggered.connect(self._toggle_auto_delete_cookies)
        privacy_menu.addAction(self._auto_delete_cookies_act)
        self._randomize_ua_act = QAction("Randomize user-agent per tab", self)
        self._randomize_ua_act.setCheckable(True)
        self._randomize_ua_act.setChecked(bool(self.config.get("randomize_user_agent", False)))
        self._randomize_ua_act.triggered.connect(self._toggle_randomize_ua)
        privacy_menu.addAction(self._randomize_ua_act)

    def _on_fullscreen_request(self, request):
        try:
            if request.toggleOn():
                self.showFullScreen()
            else:
                self.showNormal()
            request.accept()
        except Exception:
            try:
                request.reject()
            except Exception:
                pass

    def _current_tab_widget(self):
        w = self.tabs.currentWidget()
        return w

    def _current_view(self):
        w = self._current_tab_widget()
        return w.findChild(QWebEngineView) if w else None

    def _current_page(self):
        v = self._current_view()
        return v.page() if v else None

    def _back(self):
        v = self._current_view()
        if v and v.history().canGoBack():
            v.back()

    def _forward(self):
        v = self._current_view()
        if v and v.history().canGoForward():
            v.forward()

    def _reload(self):
        v = self._current_view()
        if v:
            v.reload()

    def _load_home_page(self, tab_index: int):
        """Load the configured home page into the given tab."""
        try:
            if self.config.get("home_page") == "local":
                self._load_start_page(tab_index)
            else:
                url = self.config.get("home_page", "about:blank")
                w = self.tabs.widget(tab_index)
                view = w.findChild(QWebEngineView) if w else None
                if view:
                    view.setUrl(QUrl(url))
        except Exception:
            pass

    def _home(self):
        try:
            self._load_home_page(self.tabs.currentIndex())
        except Exception:
            pass

    def _load_start_page(self, tab_index: int):
        try:
            w = self.tabs.widget(tab_index)
            view = w.findChild(QWebEngineView) if w else None
            if not view:
                return
            path = (self.storage_path / "start_page.html").resolve()
            if not _path_inside_storage(path, self.storage_path):
                view.setUrl(QUrl("about:blank"))
                return
            try:
                html = START_PAGE_HTML.replace("{logo_data_uri}", get_logo_data_uri())
                path.write_text(html, encoding="utf-8")
                _secure_file_permissions(path)
                view.setUrl(QUrl.fromLocalFile(str(path)))
            except OSError:
                view.setUrl(QUrl("about:blank"))
        except Exception:
            try:
                v = self._current_view()
                if v:
                    v.setUrl(QUrl("about:blank"))
            except Exception:
                pass

    def _load_welcome_page(self, tab_index: int):
        w = self.tabs.widget(tab_index)
        view = w.findChild(QWebEngineView) if w else None
        if not view:
            return
        welcome_path = (self.storage_path / "welcome.html").resolve()
        start_path = (self.storage_path / "start_page.html").resolve()
        if not _path_inside_storage(welcome_path, self.storage_path) or not _path_inside_storage(start_path, self.storage_path):
            self._load_start_page(tab_index)
            return
        try:
            start_path.write_text(
                START_PAGE_HTML.replace("{logo_data_uri}", get_logo_data_uri()),
                encoding="utf-8",
            )
            _secure_file_permissions(start_path)
            start_url = "file:///" + str(start_path).replace("\\", "/")
            html = WELCOME_PAGE_HTML.replace("{logo_data_uri}", get_logo_data_uri()).replace("{start_page_url}", start_url)
            welcome_path.write_text(html, encoding="utf-8")
            _secure_file_permissions(welcome_path)
            view.setUrl(QUrl.fromLocalFile(str(welcome_path)))
        except OSError:
            self._load_start_page(tab_index)

    def _add_tab(self, url: str = None):
        self._tab_id_counter += 1
        tab_id = self._tab_id_counter
        profile = self._profile_for_tab(tab_id)
        page = PrivateSearchPage(profile, get_effective_blocked_suffixes(self.config), bool(self.config.get("resist_fingerprinting")), self)
        view = QWebEngineView(self)
        view.setPage(page)
        container = QWidget()
        container.setProperty("tab_id", tab_id)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(view)
        idx = self.tabs.addTab(container, "New tab")
        self.tabs.setCurrentIndex(idx)
        page.urlChanged.connect(lambda u, i=idx: self._on_url_changed(i, u))
        try:
            page.fullScreenRequested.connect(self._on_fullscreen_request)
        except AttributeError:
            pass
        if url:
            view.setUrl(QUrl(url))
        else:
            view.setUrl(QUrl("about:blank"))
            if self.tabs.count() == 1:
                if is_first_run(self.storage_path):
                    QTimer.singleShot(0, lambda: self._load_welcome_page(0))
                else:
                    QTimer.singleShot(0, lambda: self._load_home_page(0))
        return view

    def _close_tab(self, index: int):
        if self.tabs.count() <= 1:
            return
        w = self.tabs.widget(index)
        tab_id = w.property("tab_id") if w else None
        if (self.per_tab_isolated and tab_id is not None
                and tab_id in self._profiles
                and self.config.get("auto_delete_cookies_on_tab_close")):
            try:
                self._profiles[tab_id].cookieStore().deleteAllCookies()
            except Exception:
                pass
        self.tabs.removeTab(index)
        if self.per_tab_isolated and tab_id is not None and tab_id in self._profiles:
            def _drop_profile_after_tab_gone():
                if tab_id in self._profiles:
                    del self._profiles[tab_id]
            try:
                w.destroyed.connect(lambda: _drop_profile_after_tab_gone())
            except Exception:
                _drop_profile_after_tab_gone()
            w.deleteLater()
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            v = w.findChild(QWebEngineView) if w else None
            if v and v.page():
                try:
                    v.page().urlChanged.disconnect()
                except TypeError:
                    pass
                page = v.page()
                page.urlChanged.connect(lambda u, i=i: self._on_url_changed(i, u))

    def _is_start_page(self, url: "QUrl") -> bool:
        if not url.isValid() or not url.isLocalFile():
            return False
        try:
            p = Path(url.toLocalFile()).resolve()
            expected = (self.storage_path / "start_page.html").resolve()
            return p == expected and _path_inside_storage(p, self.storage_path)
        except Exception:
            return False

    def _is_welcome_page(self, url: "QUrl") -> bool:
        if not url.isValid() or not url.isLocalFile():
            return False
        try:
            p = Path(url.toLocalFile()).resolve()
            expected = (self.storage_path / "welcome.html").resolve()
            return p == expected and _path_inside_storage(p, self.storage_path)
        except Exception:
            return False

    def _on_tab_changed(self, index: int):
        if index < 0:
            return
        v = self.tabs.widget(index).findChild(QWebEngineView) if self.tabs.widget(index) else None
        if v and v.url().isValid():
            if self._is_start_page(v.url()) or self._is_welcome_page(v.url()):
                self.url_bar.clear()
            else:
                self.url_bar.setText(v.url().toString())
        else:
            self.url_bar.clear()

    def _on_url_changed(self, tab_index: int, url: QUrl):
        if self.tabs.currentIndex() != tab_index:
            return
        if is_first_run(self.storage_path) and not self._is_welcome_page(url):
            mark_welcome_done(self.storage_path)
        if self._is_start_page(url):
            self.url_bar.clear()
            self.tabs.setTabText(tab_index, "New tab")
            return
        if self._is_welcome_page(url):
            self.url_bar.clear()
            self.tabs.setTabText(tab_index, "Welcome")
            return
        self.url_bar.setText(url.toString())
        if url.isValid() and url.scheme() in ("http", "https"):
            self._append_history(url.toString())
            origin = f"{url.scheme()}://{url.host()}"
            self.interceptor.clear_allowed_origin()
            self.interceptor.set_allowed_origin(origin)
        title = url.toString() or "New tab"
        if len(title) > 24:
            title = title[:21] + "..."
        self.tabs.setTabText(tab_index, title)

    def _toggle_hardened(self):
        self.interceptor.set_hardened(self.hardened_act.isChecked())
        self.statusBar().showMessage(
            "Hardened (same-origin only): " + ("on" if self.hardened_act.isChecked() else "off"),
            3000,
        )

    def _navigate(self):
        raw = self.url_bar.text().strip()
        if not raw:
            return
        url_str = strip_tracking_params(raw)
        if "://" not in url_str and is_likely_url(url_str):
            url_str = "https://" + url_str
        blocked = get_effective_blocked_suffixes(self.config)
        dest = extract_redirect_destination(url_str, blocked)
        if dest:
            final = dest
        elif is_likely_url(url_str):
            final = strip_tracking_params(url_str)
            if "://" not in final:
                final = "https://" + final
        else:
            override = self.config.get("local_search_override")
            if override:
                try:
                    with open(override, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    template = data.get("search_engine_url") or self.config.get("search_engine_url", "")
                except Exception:
                    template = self.config.get("search_engine_url", "https://html.duckduckgo.com/html/?q={q}")
            else:
                template = self.config.get("search_engine_url", "https://html.duckduckgo.com/html/?q={q}")
            final = build_search_url(template, raw)
        v = self._current_view()
        if v:
            v.setUrl(QUrl(final))

    def _append_history(self, url: str):
        hist = load_json_file(self.history_path, [])
        if not isinstance(hist, list):
            hist = []
        hist = [e for e in hist if isinstance(e, dict) and e.get("url") != url]
        hist.insert(0, {"url": url, "title": url})
        save_json_file(self.history_path, hist[: self.max_history])

    def _show_bookmarks_menu(self):
        bookmarks = load_json_file(self.bookmarks_path, [])
        if not isinstance(bookmarks, list):
            bookmarks = []
        menu = QMenu(self)
        for b in bookmarks[:50]:
            if isinstance(b, dict) and b.get("url"):
                a = menu.addAction(b.get("title") or b["url"])
                a.triggered.connect(lambda checked, u=b["url"]: self._navigate_to(u))
        menu.addSeparator()
        menu.addAction("Import from Chrome", self._import_from_chrome)
        menu.addAction("Add current page", self._add_bookmark)
        menu.addAction("Clear bookmarks", self._clear_bookmarks)
        menu.exec(QCursor.pos())

    def _navigate_to(self, url: str):
        v = self._current_view()
        if v:
            v.setUrl(QUrl(url))

    def _add_bookmark(self):
        v = self._current_view()
        if not v or not v.url().isValid():
            self.statusBar().showMessage("No page to bookmark.", 3000)
            return
        url = v.url().toString()
        title, ok = QInputDialog.getText(self, "Add bookmark", "Title:", text=url)
        if not ok:
            return
        bookmarks = load_json_file(self.bookmarks_path, [])
        if not isinstance(bookmarks, list):
            bookmarks = []
        bookmarks.append({"url": url, "title": title or url})
        save_json_file(self.bookmarks_path, bookmarks)
        self.statusBar().showMessage("Bookmark saved.", 3000)

    def _clear_bookmarks(self):
        save_json_file(self.bookmarks_path, [])
        self.statusBar().showMessage("Bookmarks cleared.", 3000)

    def _import_from_chrome(self):
        profile = _chrome_profile_path()
        if not profile:
            self.statusBar().showMessage("Chrome profile not found.", 5000)
            return
        existing_bm = load_json_file(self.bookmarks_path, [])
        if not isinstance(existing_bm, list):
            existing_bm = []
        existing_urls = {b.get("url") for b in existing_bm if isinstance(b, dict) and b.get("url")}
        imported_bm = import_chrome_bookmarks(profile)
        added = 0
        for b in imported_bm:
            if b.get("url") and b["url"] not in existing_urls:
                existing_bm.append({"url": b["url"], "title": b.get("title") or b["url"]})
                existing_urls.add(b["url"])
                added += 1
        save_json_file(self.bookmarks_path, existing_bm)
        existing_hist = load_json_file(self.history_path, [])
        if not isinstance(existing_hist, list):
            existing_hist = []
        existing_hist_urls = {e.get("url") for e in existing_hist if isinstance(e, dict) and e.get("url")}
        imported_hist = import_chrome_history(profile, self.max_history)
        hist_added = 0
        for e in imported_hist:
            if e.get("url") and e["url"] not in existing_hist_urls:
                existing_hist.insert(0, {"url": e["url"], "title": e.get("title") or e["url"]})
                existing_hist_urls.add(e["url"])
                hist_added += 1
        existing_hist = existing_hist[: self.max_history]
        save_json_file(self.history_path, existing_hist)
        msg = f"Imported from Chrome: {added} bookmarks, {hist_added} history entries."
        self.statusBar().showMessage(msg, 6000)

    def _show_history_menu(self):
        hist = load_json_file(self.history_path, [])
        if not isinstance(hist, list):
            hist = []
        menu = QMenu(self)
        for e in hist[:30]:
            if isinstance(e, dict) and e.get("url"):
                a = menu.addAction((e.get("title") or e["url"])[:60])
                a.triggered.connect(lambda checked, u=e["url"]: self._navigate_to(u))
        menu.addSeparator()
        menu.addAction("Clear history", self._clear_history)
        menu.exec(QCursor.pos())

    def _clear_history(self):
        save_json_file(self.history_path, [])
        self.statusBar().showMessage("History cleared.", 3000)


    def _clear_storage_confirm(self):
        reply = QMessageBox.question(
            self,
            "Clear local storage",
            "Delete cache, cookies, and local storage for this browser? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._clear_storage()

    def _clear_storage(self):
        import shutil
        for name in ("cache", "persistent", "downloads", "tab_isolated"):
            d = self.storage_path / name
            if d.exists():
                try:
                    shutil.rmtree(d)
                    if name != "tab_isolated":
                        d.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
        self._profiles.clear()
        self.statusBar().showMessage("Local storage cleared.", 5000)

    def _clear_cookies_now(self):
        try:
            for p in self._profiles.values():
                p.cookieStore().deleteAllCookies()
            self.statusBar().showMessage("Cookies cleared.", 3000)
        except Exception:
            self.statusBar().showMessage("Could not clear cookies.", 3000)

    def _toggle_clear_cookies_on_exit(self):
        self.config["clear_cookies_on_exit"] = self._clear_cookies_on_exit_act.isChecked()
        try:
            save_config(self.config)
        except OSError:
            pass
        self.statusBar().showMessage(
            "Clear cookies on exit: " + ("on" if self.config["clear_cookies_on_exit"] else "off"),
            3000,
        )

    def _toggle_resist_fingerprinting(self):
        self.config["resist_fingerprinting"] = self._resist_fingerprinting_act.isChecked()
        try:
            save_config(self.config)
        except OSError:
            pass
        self.statusBar().showMessage(
            "Resist fingerprinting: " + ("on" if self.config["resist_fingerprinting"] else "off") + ". Restart browser to apply.",
            5000,
        )

    def _toggle_block_third_party_cookies(self):
        self.config["block_third_party_cookies"] = self._block_third_party_cookies_act.isChecked()
        try:
            save_config(self.config)
        except OSError:
            pass
        self.statusBar().showMessage(
            "Block third-party cookies: " + ("on" if self.config["block_third_party_cookies"] else "off") + ". Restart to apply.",
            5000,
        )

    def _toggle_block_ads(self):
        self.config["block_ads"] = self._block_ads_act.isChecked()
        if hasattr(self, "_ad_block_toolbar_act"):
            self._ad_block_toolbar_act.setChecked(self.config["block_ads"])
        self._apply_block_ads()

    def _toggle_block_ads_toolbar(self):
        self.config["block_ads"] = self._ad_block_toolbar_act.isChecked()
        self._block_ads_act.setChecked(self.config["block_ads"])
        self._apply_block_ads()

    def _apply_block_ads(self):
        try:
            save_config(self.config)
        except OSError:
            pass
        effective = get_effective_blocked_suffixes(self.config)
        self.interceptor.set_blocked_suffixes(effective)
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            view = w.findChild(QWebEngineView) if w else None
            if view and view.page() and hasattr(view.page(), "set_blocked_suffixes"):
                view.page().set_blocked_suffixes(effective)
        self.statusBar().showMessage(
            "Ad blocker: " + ("on" if self.config["block_ads"] else "off"),
            3000,
        )

    def _toggle_https_only(self):
        self.config["https_only_mode"] = self._https_only_act.isChecked()
        self.interceptor.https_only = self.config["https_only_mode"]
        try:
            save_config(self.config)
        except OSError:
            pass
        self.statusBar().showMessage(
            "HTTPS-only mode: " + ("on" if self.config["https_only_mode"] else "off"),
            3000,
        )

    def _toggle_gpc(self):
        self.config["send_gpc_header"] = self._gpc_act.isChecked()
        self.interceptor.send_gpc = self.config["send_gpc_header"]
        try:
            save_config(self.config)
        except OSError:
            pass
        self.statusBar().showMessage(
            "Global Privacy Control (Sec-GPC): " + ("on" if self.config["send_gpc_header"] else "off"),
            3000,
        )

    def _toggle_javascript(self):
        self.config["disable_javascript"] = self._disable_js_act.isChecked()
        try:
            save_config(self.config)
        except OSError:
            pass
        js_enabled = not self.config["disable_javascript"]
        for p in self._profiles.values():
            p.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, js_enabled)
        self.statusBar().showMessage(
            "JavaScript: " + ("disabled" if self.config["disable_javascript"] else "enabled"),
            3000,
        )

    def _toggle_tor(self):
        enabling = self._tor_act.isChecked()
        if enabling:
            port = _check_tor_running()
            if port is None:
                self._tor_act.setChecked(False)
                QMessageBox.warning(
                    self,
                    "Tor not detected",
                    "No Tor SOCKS5 proxy found on 127.0.0.1:9050 or :9150.\n\n"
                    "Please start the Tor service or Tor Browser first.",
                )
                return
            proxy = QNetworkProxy(
                QNetworkProxy.ProxyType.Socks5Proxy, "127.0.0.1", port
            )
            QNetworkProxy.setApplicationProxy(proxy)
            self.config["enable_tor"] = True
            self.statusBar().showMessage(
                f"TOR ACTIVE — SOCKS5 via 127.0.0.1:{port}", 5000
            )
        else:
            QNetworkProxy.setApplicationProxy(
                QNetworkProxy(QNetworkProxy.ProxyType.NoProxy)
            )
            self.config["enable_tor"] = False
            self.statusBar().showMessage("Tor proxy disabled — direct connection", 3000)
        try:
            save_config(self.config)
        except OSError:
            pass

    def _toggle_doh(self):
        self.config["dns_over_https"] = self._doh_act.isChecked()
        try:
            save_config(self.config)
        except OSError:
            pass
        self.statusBar().showMessage(
            "DNS-over-HTTPS: " + ("on" if self.config["dns_over_https"] else "off") + ". Restart browser to apply.",
            5000,
        )

    def _toggle_auto_delete_cookies(self):
        self.config["auto_delete_cookies_on_tab_close"] = self._auto_delete_cookies_act.isChecked()
        try:
            save_config(self.config)
        except OSError:
            pass
        self.statusBar().showMessage(
            "Auto-delete cookies on tab close: " + ("on" if self.config["auto_delete_cookies_on_tab_close"] else "off"),
            3000,
        )

    def _toggle_randomize_ua(self):
        self.config["randomize_user_agent"] = self._randomize_ua_act.isChecked()
        try:
            save_config(self.config)
        except OSError:
            pass
        self.statusBar().showMessage(
            "Randomize user-agent: " + ("on" if self.config["randomize_user_agent"] else "off") + ". Applies to new tabs.",
            3000,
        )

    def closeEvent(self, event):
        if self.config.get("clear_cookies_on_exit", True):
            try:
                for p in self._profiles.values():
                    p.cookieStore().deleteAllCookies()
            except Exception:
                pass
        event.accept()


def main():
    parser = argparse.ArgumentParser(description="Local-only browser (no telemetry, no cloud)")
    parser.add_argument("--dump-config", action="store_true", help="Write default config to path and exit")
    parser.add_argument("--config", type=str, default=None, help="Override config file path")
    parser.add_argument("url", nargs="?", default=None, help="Optional URL to open")
    args = parser.parse_args()

    config = load_config(args.config)

    if args.dump_config:
        save_config(DEFAULT_CONFIG)
        print("Wrote default config to:", get_config_path())
        return 0

    if not HAS_WEBENGINE:
        print("Install PyQt6 and PyQt6-WebEngine: pip install PyQt6 PyQt6-WebEngine", file=sys.stderr)
        return 1

    # Chromium flags for privacy (must be set before QApplication so engine sees them)
    flags = list(config.get("chromium_args", []))
    if config.get("use_software_video_decode"):
        flags.append("disable-accelerated-video-decode")
        flags.append("disable-accelerated-video-encode")
    if config.get("resist_fingerprinting"):
        flags.extend([
            "force-color-profile=srgb",
            "disable-font-subpixel-positioning",
        ])
    if config.get("block_third_party_cookies"):
        flags.append("test-third-party-cookie-phaseout")
    if config.get("dns_over_https"):
        flags.extend([
            "enable-features=DnsOverHttps",
            "dns-over-https-mode=secure",
            "dns-over-https-templates=https://cloudflare-dns.com/dns-query",
        ])
    existing = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    new_flags = " ".join("--" + f if not f.startswith("--") else f for f in flags)
    if new_flags:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (existing + " " + new_flags).strip()

    app = QApplication(sys.argv)
    app.setStyleSheet(DARK_STYLESHEET)

    # Auto-enable Tor proxy if saved in config
    if config.get("enable_tor"):
        tor_port = _check_tor_running()
        if tor_port:
            proxy = QNetworkProxy(
                QNetworkProxy.ProxyType.Socks5Proxy, "127.0.0.1", tor_port
            )
            QNetworkProxy.setApplicationProxy(proxy)
        else:
            config["enable_tor"] = False

    storage_path = ensure_storage_dir(config)
    win = MainWindow(config, storage_path)
    def set_icon():
        icon = get_app_icon()
        if icon is not None:
            app.setWindowIcon(icon)
    QTimer.singleShot(0, set_icon)
    if args.url:
        win.url_bar.setText(args.url)
        win._navigate()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main() or 0)
