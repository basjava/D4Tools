"""Windows WebView2 popup that lets the user pass Cloudflare and reads build responses.

The Evergreen WebView2 runtime ships with Windows 11. Python reaches it through the
WebView2 interop assemblies bundled with pywebview. A document-start script records
fetch/XHR JSON, and WebResourceResponseReceived records the same responses when page
CSP would block that script. The user clicks Read build once the planner is visible.
"""
import json
import logging
import os
from pathlib import Path
import sys
import threading

from planner_import import CAPTURE_MARKERS, BrowserImportError, response_worth_capturing

LOGGER = logging.getLogger(__name__)

_CAPTURE_JS = """
(() => {
  if (window.__d4toolsCapture) return;
  const markers = %s;
  const bag = [];
  const keep = (url, text) => {
    if (!text || text.length < 40 || text.length > 8000000) return;
    const head = text.slice(0, 12000);
    const hay = (head + "\\n" + (url || "")).toLowerCase();
    if (!markers.some((marker) => hay.includes(marker.toLowerCase()))) return;
    const trimmed = text.slice(0, 8000000);
    if (trimmed[0] === "{" || trimmed[0] === "[") {
      try { bag.push(JSON.parse(trimmed)); } catch (e) { bag.push(trimmed); }
    } else {
      bag.push(trimmed);
    }
    if (bag.length > 24) bag.shift();
  };
  window.__d4toolsCapture = bag;
  if (window.fetch) {
    const orig = window.fetch;
    window.fetch = function () {
      return orig.apply(this, arguments).then((res) => {
        try { res.clone().text().then((body) => keep(res.url, body)).catch(() => {}); } catch (e) {}
        return res;
      });
    };
  }
  const open = XMLHttpRequest.prototype.open;
  const send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    this.__d4url = url;
    return open.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function () {
    this.addEventListener("load", function () {
      try { keep(this.__d4url, this.responseText); } catch (e) {}
    });
    return send.apply(this, arguments);
  };
})();
""" % json.dumps(list(CAPTURE_MARKERS))

_HARVEST_JS = """
(() => {
  const scripts = [];
  let remaining = 8000000;
  for (const script of document.scripts) {
    const text = script.textContent || "";
    if (!/__PRELOADED_STATE__|__next_f|buildVariants|activeNodes|"variants"/.test(text)) continue;
    if (text.length > remaining) continue;
    scripts.push(text);
    remaining -= text.length;
  }
  let state = null;
  try { state = window.__PRELOADED_STATE__ || null; } catch (e) {}
  return {
    href: location.href,
    title: document.title || "",
    state,
    scripts,
    captures: window.__d4toolsCapture || [],
  };
})()
"""


def capture_planner_page(url):
    """Open ``url`` and return the build payload after the user clicks Read build."""
    if sys.platform != "win32":
        raise BrowserImportError(
            "Mobalytics 与 InfinityBuilds 需要在 Windows 上用系统自带的 WebView2 窗口导入。",
            "Mobalytics and InfinityBuilds import needs the WebView2 window on Windows.",
        )
    box = {}

    def run():
        try:
            box["value"] = _show_webview(url)
        except BrowserImportError as exc:
            box["error"] = exc
        except Exception as exc:
            LOGGER.exception("WebView2 import failed")
            box["error"] = BrowserImportError(
                f"WebView2 窗口没有打开：{exc}",
                f"The WebView2 window did not open: {exc}",
            )

    thread = threading.Thread(target=run, name="d4tools-webview2")
    thread.start()
    thread.join()
    if box.get("error") is not None:
        raise box["error"]
    return box.get("value")


def _show_webview(url):
    import ctypes
    ctypes.windll.ole32.CoInitializeEx(None, 2)
    try:
        return _run_form(url)
    finally:
        ctypes.windll.ole32.CoUninitialize()


def _run_form(url):
    try:
        from webview.util import interop_dll_path
        try:
            import clr
        except Exception:
            os.environ["PYTHONNET_RUNTIME"] = "coreclr"
            import clr
    except Exception as exc:
        raise BrowserImportError(
            "未安装 WebView2 组件。请在项目环境执行 pip install pywebview 后重试。",
            "WebView2 bindings are missing. Run pip install pywebview and try again.",
        ) from exc

    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    clr.AddReference(interop_dll_path("Microsoft.Web.WebView2.Core.dll"))
    clr.AddReference(interop_dll_path("Microsoft.Web.WebView2.WinForms.dll"))
    for platform in ("win-x64", "win-arm64", "win-x86"):
        try:
            os.environ["Path"] = os.environ.get("Path", "") + ";" + interop_dll_path(platform)
        except FileNotFoundError:
            continue

    import System.Windows.Forms as WinForms
    from System import Action, String
    from System.Drawing import Color, Font, ContentAlignment
    from System.IO import Stream
    from System.Threading.Tasks import Task, TaskScheduler
    from Microsoft.Web.WebView2.WinForms import CoreWebView2CreationProperties, WebView2

    done = {"payload": None}
    network_bodies = []
    network_texts = []
    network_lock = threading.Lock()
    holders = []

    form = WinForms.Form()
    form.Text = "D4Tools · Mobalytics / InfinityBuilds"
    form.Width = 1180
    form.Height = 820
    form.StartPosition = WinForms.FormStartPosition.CenterScreen
    form.TopMost = True
    form.BackColor = Color.FromArgb(24, 18, 14)

    panel = WinForms.Panel()
    panel.Height = 76
    panel.Dock = WinForms.DockStyle.Bottom
    panel.BackColor = Color.FromArgb(32, 24, 18)
    hint = WinForms.Label()
    hint.Dock = WinForms.DockStyle.Fill
    hint.ForeColor = Color.FromArgb(236, 214, 176)
    hint.TextAlign = ContentAlignment.MiddleLeft
    hint.Padding = WinForms.Padding(12, 0, 8, 0)
    hint.Text = (
        "请先完成 Cloudflare 验证。看到构筑（含技能树或巅峰）后，点击右侧按钮读取。\n"
        "Complete the Cloudflare check. When the build is visible, choose Read build."
    )
    button = WinForms.Button()
    button.Text = "读取构筑 / Read build"
    button.Dock = WinForms.DockStyle.Right
    button.Width = 220
    button.FlatStyle = WinForms.FlatStyle.Flat
    button.BackColor = Color.FromArgb(196, 92, 42)
    button.ForeColor = Color.White
    button.Font = Font("Segoe UI", 11)
    panel.Controls.Add(button)
    panel.Controls.Add(hint)

    cache = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "D4HelltideOverlay" / "webview2"
    cache.mkdir(parents=True, exist_ok=True)
    web = WebView2()
    web.Dock = WinForms.DockStyle.Fill
    props = CoreWebView2CreationProperties()
    props.UserDataFolder = str(cache)
    web.CreationProperties = props
    form.Controls.Add(web)
    form.Controls.Add(panel)

    def finish(payload):
        done["payload"] = payload
        form.Close()

    def show_waiting(message):
        hint.Text = message

    def harvest():
        scheduler = TaskScheduler.FromCurrentSynchronizationContext()

        def on_script(task):
            try:
                raw = json.loads(task.Result)
            except Exception:
                LOGGER.debug("Could not decode the build page", exc_info=True)
                show_waiting("还没有读到构筑数据。请确认当前是构筑页，而不是验证页。\nNo build data yet. Stay on the build page, not the check page.")
                return
            with network_lock:
                bodies = list(network_bodies)
                texts = list(network_texts)
            captures = raw.get("captures") if isinstance(raw, dict) else None
            if isinstance(captures, list):
                for entry in captures:
                    if isinstance(entry, (dict, list)):
                        bodies.append(entry)
                    elif isinstance(entry, str):
                        texts.append(entry)
            payload = {
                "url": (raw or {}).get("href") or url,
                "title": (raw or {}).get("title") or "",
                "state": (raw or {}).get("state"),
                "scripts": (raw or {}).get("scripts") or [],
                "bodies": bodies,
                "texts": texts,
            }
            if not payload["state"] and not payload["scripts"] and not payload["bodies"] and not payload["texts"]:
                show_waiting("还没有读到构筑数据。请等页面加载完再点一次。\nNo build data yet. Wait for the page, then try again.")
                return
            finish(payload)

        holders.append(on_script)
        web.ExecuteScriptAsync(_HARVEST_JS).ContinueWith(Action[Task[String]](on_script), scheduler)

    def on_click(_sender, _args):
        try:
            harvest()
        except Exception:
            LOGGER.exception("Could not read the planner page")
            show_waiting("读取失败。请等页面加载完再点一次。\nRead failed. Wait for the page, then try again.")

    def on_response(_sender, args):
        try:
            target = str(args.Request.Uri)
            status = int(args.Response.StatusCode)
        except Exception:
            return
        if status != 200 or not _url_may_carry_build(target):
            return
        try:
            task = args.Response.GetContentAsync()
        except Exception:
            LOGGER.debug("WebView2 could not open a response stream", exc_info=True)
            return

        def on_body(task):
            try:
                from System.IO import StreamReader
                reader = StreamReader(task.Result)
                text = str(reader.ReadToEnd())
                reader.Dispose()
            except Exception:
                LOGGER.debug("Could not read a planner response", exc_info=True)
                return
            if not response_worth_capturing(target, text):
                return
            with network_lock:
                if text.lstrip()[:1] in "{[":
                    try:
                        network_bodies.append(json.loads(text))
                        return
                    except ValueError:
                        pass
                network_texts.append(text[:8_000_000])

        holders.append(on_body)
        try:
            task.ContinueWith(Action[Task[Stream]](on_body))
        except Exception:
            LOGGER.debug("Could not subscribe to a planner response", exc_info=True)

    def on_ready(sender, args):
        if not args.IsSuccess:
            message = str(args.InitializationException)
            done["payload"] = BrowserImportError(
                f"WebView2 初始化失败：{message}",
                f"WebView2 failed to start: {message}",
            )
            form.Close()
            return
        core = sender.CoreWebView2
        core.Settings.IsWebMessageEnabled = True
        core.Settings.AreDefaultScriptDialogsEnabled = True
        core.Settings.AreBrowserAcceleratorKeysEnabled = True
        core.WebResourceResponseReceived += on_response

        def on_script_ready(task):
            # AddScriptToExecuteOnDocumentCreatedAsync completions run on a thread-pool
            # thread. WebView2 is STA-only, so Navigate must be marshalled back to the
            # WinForms UI thread or the control stays on blank about:blank with no requests.
            def navigate():
                try:
                    task.Result
                except Exception:
                    LOGGER.debug("Document-start capture script was not installed", exc_info=True)
                try:
                    core.Navigate(url)
                except Exception as exc:
                    LOGGER.exception("WebView2 Navigate failed for %s", url)
                    done["payload"] = BrowserImportError(
                        f"无法打开页面：{exc}",
                        f"Could not open the page: {exc}",
                    )
                    form.Close()

            try:
                form.BeginInvoke(Action(navigate))
            except Exception:
                navigate()

        holders.append(on_script_ready)
        core.AddScriptToExecuteOnDocumentCreatedAsync(_CAPTURE_JS).ContinueWith(
            Action[Task[String]](on_script_ready)
        )

    holders.extend((on_click, on_ready, on_response, harvest, finish))
    button.Click += on_click
    web.CoreWebView2InitializationCompleted += on_ready
    web.EnsureCoreWebView2Async(None)
    WinForms.Application.Run(form)
    payload = done["payload"]
    if isinstance(payload, BrowserImportError):
        raise payload
    return payload


def _url_may_carry_build(url):
    lowered = str(url or "").lower().split("?", 1)[0]
    if lowered.endswith((
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".css",
        ".woff", ".woff2", ".mp4", ".map",
    )):
        return False
    interesting = ("graphql", "/api/", "build-data", "datasets/", ".json", "page-data", "planner", "diablo-4/", "infinitybuilds.gg/")
    return any(token in lowered for token in interesting)
