"""Embedded build reference panel with background planner imports."""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import re
import tkinter as tk
from tkinter import font as tkfont, ttk
import webbrowser

from aspects_data import (
    ASPECTS,
    clean_aspect_search,
    lookup_aspect,
)
from build_cache import delete_cached_build, load_cached_build, save_cached_build
from build_guide import localize_section_title
from builds import (
    SUPPORTED_BUILD_SOURCES,
    build_aspect_targets,
    build_gear_targets,
    build_sidebar_panel_data,
    fetch_build,
    format_paragon_plan,
    gear_audit,
    gear_targets,
    steps,
)
from mercenary_warplan_data import format_mercenary_lines, format_warplan_lines
from res_scale import ui_dpi_scale

SLOT_LABELS = {
    "0": ("头盔", "Helm"),
    "1": ("胸部", "Chest"),
    "2": ("手套", "Gloves"),
    "3": ("裤子", "Pants"),
    "4": ("靴子", "Boots"),
    "5": ("武器", "Weapon"),
    "6": ("副手", "Off-Hand"),
    "7": ("戒指", "Ring"),
    "8": ("护符", "Amulet"),
    "9": ("戒指 1", "Ring 1"),
    "10": ("戒指 2", "Ring 2"),
    "11": ("副手", "Off-Hand"),
    "12": ("武器 3", "Weapon 3"),
    "13": ("武器 4", "Weapon 4"),
    "head": ("头盔", "Helm"),
    "helm": ("头盔", "Helm"),
    "torso": ("胸甲", "Chest"),
    "chest": ("胸甲", "Chest"),
    "chestarmor": ("胸部", "Chest"),
    "hands": ("手套", "Gloves"),
    "gloves": ("手套", "Gloves"),
    "legs": ("裤子", "Pants"),
    "pants": ("裤子", "Pants"),
    "feet": ("靴子", "Boots"),
    "boots": ("靴子", "Boots"),
    "neck": ("项链", "Amulet"),
    "amulet": ("项链", "Amulet"),
    "ring": ("戒指", "Ring"),
    "ring1": ("戒指 1", "Ring 1"),
    "ring2": ("戒指 2", "Ring 2"),
    "ringleft": ("戒指 1", "Ring 1"),
    "ringright": ("戒指 2", "Ring 2"),
    "mainhand": ("主手", "Main Hand"),
    "weapon": ("武器", "Weapon"),
    "offhand": ("副手", "Off-Hand"),
    "focus": ("副手", "Off-Hand"),
    "1hfocus": ("副手", "Off-Hand"),
    "focusbookoffhand": ("副手", "Off-Hand"),
    "1hwand": ("武器", "Weapon"),
    "wand": ("武器", "Weapon"),
    "staff": ("武器", "Weapon"),
    "ranged": ("远程", "Ranged"),
    "2h": ("双手武器", "2H Weapon"),
    "2hslash": ("双手武器", "2H Weapon"),
    "2hblunt": ("双手武器", "2H Weapon"),
    "1hmain": ("单手主手", "1H Main"),
    "1hoff": ("单手副手", "1H Off"),
}

# Selected-tab fill that stays readable on classic ttk (Windows vista ignores plain Tab bg).
_BUILD_TAB_SELECTED = "#c5ddf6"
_BUILD_TAB_IDLE = "#ececec"
_BUILD_TAB_HOVER = "#d9ebfa"
_BUILD_NOTEBOOK_STYLE = "Build.TNotebook"


def apply_build_notebook_style(root):
    """Make the active build-panel tab stand out with a light-blue background."""
    style = ttk.Style(root)
    if getattr(root, "_build_notebook_style_ready", False):
        return _BUILD_NOTEBOOK_STYLE
    try:
        # Vista/xpnative tab elements ignore background; borrow clam's paintable tab.
        style.element_create("Build.Notebook.tab", "from", "clam")
    except tk.TclError:
        # Element may already exist after a previous panel open in the same process.
        pass
    style.layout(
        f"{_BUILD_NOTEBOOK_STYLE}.Tab",
        [
            (
                "Build.Notebook.tab",
                {
                    "sticky": "nswe",
                    "children": [
                        (
                            "Notebook.padding",
                            {
                                "side": "top",
                                "sticky": "nswe",
                                "children": [
                                    (
                                        "Notebook.focus",
                                        {
                                            "side": "top",
                                            "sticky": "nswe",
                                            "children": [
                                                ("Notebook.label", {"side": "top", "sticky": ""}),
                                            ],
                                        },
                                    )
                                ],
                            },
                        )
                    ],
                },
            )
        ],
    )
    style.configure(_BUILD_NOTEBOOK_STYLE, tabmargins=(2, 5, 2, 0))
    style.configure(
        f"{_BUILD_NOTEBOOK_STYLE}.Tab",
        background=_BUILD_TAB_IDLE,
        padding=(12, 5),
        lightcolor=_BUILD_TAB_IDLE,
        bordercolor="#b0b0b0",
    )
    style.map(
        f"{_BUILD_NOTEBOOK_STYLE}.Tab",
        background=[
            ("selected", _BUILD_TAB_SELECTED),
            ("active", _BUILD_TAB_HOVER),
        ],
        lightcolor=[
            ("selected", _BUILD_TAB_SELECTED),
            ("active", _BUILD_TAB_HOVER),
        ],
        expand=[("selected", [1, 1, 1, 0])],
    )
    root._build_notebook_style_ready = True
    return _BUILD_NOTEBOOK_STYLE


def format_slot_name(slot, english):
    zh, en = SLOT_LABELS.get(str(slot).strip().lower(), (str(slot), str(slot)))
    return en if english else zh


def humanize_build_label(value):
    """Turn planner ids / camelCase keys into readable labels; keep CJK as-is."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    if re.search(r"[\u4e00-\u9fff]", raw):
        return raw
    tail = raw
    if "_" in raw:
        prefix, rest = raw.split("_", 1)
        if prefix.isascii() and prefix.isalpha() and rest:
            tail = rest
    spaced = re.sub(r"[-_]+", " ", tail)
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", spaced)
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
    return " ".join(part.capitalize() if part.islower() else part for part in spaced.split())


def configure_overview_text(widget):
    """Apply section/item tags used by the build overview panel."""
    base = tkfont.nametofont(widget.cget("font") if widget.cget("font") else "TkDefaultFont")
    try:
        size = int(base.cget("size"))
    except (TypeError, ValueError, tk.TclError):
        size = 10
    header = base.copy()
    header.configure(weight="bold", size=max(size + 1, size))
    widget.configure(
        font=base,
        padx=10,
        pady=8,
        background="#fbfcfe",
        foreground="#1f1f1f",
        relief="flat",
        borderwidth=0,
        highlightthickness=0,
    )
    widget.tag_configure("section", font=header, foreground="#1f5f8b", spacing1=12, spacing3=3)
    widget.tag_configure("body", lmargin1=6, lmargin2=6, spacing1=2, spacing3=3)
    widget.tag_configure("item", lmargin1=14, lmargin2=28, spacing1=1)
    widget.tag_configure("muted", foreground="#667085", lmargin1=14, lmargin2=28, spacing1=1)
    widget.tag_configure("empty", foreground="#98a2b3", spacing1=8)
    widget.tag_configure("link", foreground="#1565c0", underline=True)


_URL_RE = re.compile(r"https?://[^\s)\]<>\"'，。；、]+")


def build_intro_segments(profile, *, english):
    """Return tagged intro/guide segments: (tag, text_with_newline)."""
    tr = (lambda zh, en: en if english else zh)
    raw_guide = profile.get("guide") if isinstance(profile, dict) else None
    sections = []
    if isinstance(raw_guide, (list, tuple)):
        for entry in raw_guide:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                body = str(entry[1] or "").strip()
                if body:
                    sections.append((str(entry[0] or ""), body))
    elif isinstance(raw_guide, str) and raw_guide.strip():
        sections.append(("overview", raw_guide.strip()))

    if not sections:
        return [("empty", tr("该构筑未提供简介或攻略说明。", "No build introduction or guide notes provided."))]

    segments = []
    for raw_title, body in sections:
        heading = localize_section_title(raw_title, english=english)
        if segments:
            segments.append(("body", "\n"))
        if heading:
            segments.append(("section", f"{heading}\n"))
        for line in body.split("\n"):
            stripped = line.strip()
            if not stripped:
                segments.append(("body", "\n"))
            elif stripped.startswith(("• ", "- ", "* ")):
                bullet = stripped[2:].strip()
                segments.append(("item", f"• {bullet}\n"))
            else:
                segments.append(("body", f"{stripped}\n"))
    return segments


def write_intro_text(widget, segments):
    """Replace intro Text contents with tagged segments and clickable URL links."""
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    for tag in list(widget.tag_names()):
        if tag.startswith("url-"):
            widget.tag_delete(tag)
    if not segments:
        widget.insert("end", "", ("empty",))
    else:
        url_idx = 0
        for tag, text in segments:
            pos = 0
            for match in _URL_RE.finditer(text):
                start, end = match.span()
                if start > pos:
                    widget.insert("end", text[pos:start], (tag,))
                url = match.group(0)
                url_tag = f"url-{url_idx}"
                url_idx += 1
                widget.insert("end", url, (tag, "link", url_tag))
                widget.tag_bind(url_tag, "<Button-1>", lambda _e, u=url: webbrowser.open(u))
                widget.tag_bind(url_tag, "<Enter>", lambda _e: widget.configure(cursor="hand2"))
                widget.tag_bind(url_tag, "<Leave>", lambda _e: widget.configure(cursor=""))
                pos = end
            if pos < len(text):
                widget.insert("end", text[pos:], (tag,))
    widget.configure(state="disabled")


def build_overview_segments(profile, items, *, english, skill_data, paragon_data):
    """Return tagged overview segments: (tag, text_with_newline)."""
    tr = (lambda zh, en: en if english else zh)
    segments = []

    def section(title):
        if segments:
            segments.append(("item", "\n"))
        segments.append(("section", f"{title}\n"))

    def item(text, *, muted=False):
        tag = "muted" if muted else "item"
        segments.append((tag, f"• {text}\n"))

    skills = [humanize_build_label(name) for name in (profile.get("skillBar") or ()) if isinstance(name, str) and name]
    section(tr("技能栏", "Skill bar"))
    if skills:
        for idx, name in enumerate(skills, 1):
            item(f"{idx}. {name}")
    else:
        item(tr("（未配置）", "(none)"), muted=True)

    for field, title in (
        ("specialization", tr("专精", "Specialization")),
        ("talismans", tr("护身符", "Talismans")),
    ):
        values = [humanize_build_label(value) for value in (profile.get(field) or ()) if value]
        if not values:
            continue
        section(title)
        for value in values:
            item(value)

    if isinstance(skill_data, dict) and skill_data:
        section(tr("技能节点 / 点数", "Skill nodes / ranks"))
        ranked = [
            (humanize_build_label(node), int(rank))
            for node, rank in skill_data.items()
            if rank
        ]
        ranked.sort(key=lambda pair: (-pair[1], pair[0].lower()))
        width = max((len(name) for name, _rank in ranked), default=0)
        for name, rank in ranked:
            item(f"{name.ljust(width)}  × {rank}")

    if isinstance(paragon_data, list) and paragon_data:
        section(tr("巅峰盘计划", "Paragon plan"))
        plan_lines = format_paragon_plan(paragon_data, english=english)
        if plan_lines:
            for line in plan_lines:
                item(line)
        else:
            for idx, board in enumerate(paragon_data, 1):
                if not isinstance(board, dict):
                    continue
                name = (
                    (board.get("name_en") if english else board.get("name_zh"))
                    or board.get("name")
                    or str(board.get("id") or f"Board {idx}")
                )
                rot = int(board.get("rotation") or 0) % 4
                item(
                    f"{idx}. {humanize_build_label(name)} · "
                    + (f"Rotate {rot}x" if english else f"旋转{rot}次")
                )

    merc_lines = format_mercenary_lines(profile.get("mercenary"), english=english)
    if merc_lines:
        section(tr("雇佣兵", "Mercenary"))
        for line in merc_lines:
            item(line)

    wp_lines = format_warplan_lines(profile.get("war_plans"), english=english)
    if wp_lines:
        section(tr("战争计划", "War Plans"))
        for line in wp_lines:
            item(line)

    section(tr("关注的威能与暗金", "Tracked aspects & uniques"))
    gear_rows = list(gear_targets(profile, items))
    if gear_rows:
        for slot, name, base, power in gear_rows:
            slot_label = format_slot_name(slot, english)
            title = humanize_build_label(name) or humanize_build_label(base) or str(name)
            detail = humanize_build_label(base) if base and base != name else ""
            suffix = f" · #{power}" if power else ""
            if detail and detail.lower() != title.lower():
                item(f"{slot_label}  ·  {title}{suffix}")
                item(detail, muted=True)
            else:
                item(f"{slot_label}  ·  {title}{suffix}")
    else:
        item(tr("（无关注条目）", "(none tracked)"), muted=True)

    return segments


def write_overview_text(widget, segments):
    """Replace overview Text contents with tagged segments."""
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    if not segments:
        widget.insert("end", "", ("empty",))
    else:
        for tag, text in segments:
            widget.insert("end", text, (tag,))
    widget.configure(state="disabled")


def attach_hover_tip(widget, text_getter, *, delay_ms=280, wrap=None, extra_hide=()):
    """Show a temporary tooltip below `widget` while the pointer stays over it."""
    popup = None
    timer = None

    def hide(_event=None):
        nonlocal popup, timer
        if timer is not None:
            widget.after_cancel(timer)
            timer = None
        if popup is not None:
            popup.destroy()
            popup = None

    def show():
        nonlocal popup, timer
        timer = None
        value = text_getter()
        if not value or not str(value).strip():
            return
        popup = tk.Toplevel(widget)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        scale = max(1.0, widget.winfo_fpixels("1i") / 96.0)
        wraplength = wrap
        if wraplength is None:
            wraplength = min(round(680 * scale), widget.winfo_screenwidth() - 32)
        tk.Label(
            popup,
            text=str(value),
            justify="left",
            padx=8,
            pady=5,
            relief="solid",
            borderwidth=1,
            wraplength=wraplength,
            background="#fff8dc",
            foreground="#202020",
        ).pack()
        popup.update_idletasks()
        width, height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        x = min(widget.winfo_rootx(), widget.winfo_screenwidth() - width - 8)
        y = widget.winfo_rooty() + widget.winfo_height() + 5
        if y + height > widget.winfo_screenheight():
            y = widget.winfo_rooty() - height - 5
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        popup.deiconify()

    def schedule(_event):
        nonlocal timer
        hide()
        timer = widget.after(delay_ms, show)

    widget.bind("<Enter>", schedule, add="+")
    hide_events = ("<Leave>", "<ButtonPress>", "<Unmap>", "<Destroy>", *extra_hide)
    for event in hide_events:
        widget.bind(event, hide, add="+")
    return hide


def show_full_link_on_hover(link):
    """Show the complete URL + remark when hovering/focusing the combobox or its dropdown rows."""
    popup = None
    timer = None
    last_text = None

    def hide(_event=None):
        nonlocal popup, timer, last_text
        if timer is not None:
            try:
                link.after_cancel(timer)
            except tk.TclError:
                pass
            timer = None
        if popup is not None:
            try:
                popup.destroy()
            except tk.TclError:
                pass
            popup = None
        last_text = None

    def show_text(value, anchor_x=None, anchor_y=None, avoid_y=None):
        nonlocal popup, timer, last_text
        timer = None
        text = str(value or "").strip()
        if not text:
            hide()
            return
        if popup is not None and text == last_text:
            return
        if popup is not None:
            try:
                popup.destroy()
            except tk.TclError:
                pass
            popup = None
        last_text = text
        popup = tk.Toplevel(link)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        scale = max(1.0, link.winfo_fpixels("1i") / 96.0)
        screen_w = link.winfo_screenwidth()
        screen_h = link.winfo_screenheight()
        wraplength = max(round(480 * scale), min(round(1080 * scale), screen_w - 32))
        tk.Label(
            popup,
            text=text,
            justify="left",
            padx=9,
            pady=5,
            relief="solid",
            borderwidth=1,
            wraplength=wraplength,
            background="#fff8dc",
            foreground="#202020",
        ).pack()
        popup.update_idletasks()
        width, height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        x = link.winfo_rootx() if anchor_x is None else anchor_x
        x = max(8, min(x, screen_w - width - 8))
        if anchor_y is None:
            y = link.winfo_rooty() + link.winfo_height() + 5
            if y + height > screen_h - 8:
                y = link.winfo_rooty() - height - 5
        else:
            y = anchor_y
            if y + height > screen_h - 8:
                y = (avoid_y - height - 6) if avoid_y is not None else (screen_h - height - 8)
        popup.geometry(f"+{x}+{max(8, y)}")
        popup.deiconify()

    def schedule_entry(_event=None):
        nonlocal timer
        if timer is not None:
            try:
                link.after_cancel(timer)
            except tk.TclError:
                pass
            timer = None
        timer = link.after(180, lambda: show_text(link.get()))

    link.bind("<Enter>", schedule_entry, add="+")
    link.bind("<FocusIn>", schedule_entry, add="+")
    for event in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<KeyPress>", "<Unmap>", "<Destroy>", "<<ComboboxSelected>>"):
        link.bind(event, hide, add="+")

    # Auto-widen the combobox popdown listbox AND show full URL + remark on row hover/arrow keys.
    popdown_bound = {"done": False}
    popdown_refs = []  # Prevent GC of Tcl command registrations.

    def widen_popdown():
        try:
            pop = str(link.tk.call("ttk::combobox::PopdownWindow", str(link)))
            lb = f"{pop}.f.l"
            values = link.cget("values") or ()
            if not values:
                return
            scale = max(1.0, link.winfo_fpixels("1i") / 96.0)
            lb_font_spec = link.tk.call(lb, "cget", "-font")
            measure_font = tkfont.Font(root=link, font=lb_font_spec) if lb_font_spec else tkfont.nametofont("TkDefaultFont", root=link)
            max_px = max((measure_font.measure(str(item)) for item in values), default=0)
            screen_w = link.winfo_screenwidth()
            desired_w = max(link.winfo_width(), min(max_px + round(38 * scale), screen_w - 32))
            geo = str(link.tk.call("wm", "geometry", pop))
            m = re.match(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$", geo)
            if not m:
                return
            _cur_w, cur_h, cur_x, cur_y = map(int, m.groups())
            new_x = max(8, min(cur_x, screen_w - desired_w - 8))
            link.tk.call("wm", "geometry", pop, f"{desired_w}x{cur_h}+{new_x}+{cur_y}")
        except tk.TclError:
            pass

    def bind_popdown():
        if popdown_bound["done"]:
            return
        try:
            pop = str(link.tk.call("ttk::combobox::PopdownWindow", str(link)))
            lb = f"{pop}.f.l"

            def on_lb_motion(x_str, y_str):
                try:
                    y_val = int(y_str)
                    size = int(link.tk.call(lb, "size"))
                    if size <= 0:
                        hide()
                        return
                    idx = int(link.tk.call(lb, "nearest", y_val))
                    bbox = link.tk.call(lb, "bbox", idx)
                    if not bbox:
                        hide()
                        return
                    bx, by, _bw, bh = (int(v) for v in link.tk.splitlist(bbox))
                    if not (by <= y_val <= by + bh):
                        hide()
                        return
                    item_text = str(link.tk.call(lb, "get", idx))
                    pop_x = int(link.tk.call("winfo", "rootx", pop))
                    pop_y = int(link.tk.call("winfo", "rooty", pop))
                    pop_h = int(link.tk.call("winfo", "height", pop))
                    row_top = int(link.tk.call("winfo", "rooty", lb)) + by
                    # Place full-text preview cleanly below the dropdown (or above the hovered row).
                    show_text(item_text, anchor_x=pop_x, anchor_y=pop_y + pop_h + 4, avoid_y=row_top)
                except (tk.TclError, ValueError):
                    hide()

            def on_lb_key():
                try:
                    cur = link.tk.call(lb, "curselection")
                    if not cur:
                        return
                    idx = int(link.tk.splitlist(cur)[0])
                    item_text = str(link.tk.call(lb, "get", idx))
                    pop_x = int(link.tk.call("winfo", "rootx", pop))
                    pop_y = int(link.tk.call("winfo", "rooty", pop))
                    pop_h = int(link.tk.call("winfo", "height", pop))
                    show_text(item_text, anchor_x=pop_x, anchor_y=pop_y + pop_h + 4, avoid_y=pop_y)
                except (tk.TclError, ValueError):
                    hide()

            def on_pop_hide():
                hide()

            def on_pop_map():
                link.after_idle(widen_popdown)

            motion_cmd = link.register(on_lb_motion)
            key_cmd = link.register(on_lb_key)
            hide_cmd = link.register(on_pop_hide)
            map_cmd = link.register(on_pop_map)
            popdown_refs.extend((motion_cmd, key_cmd, hide_cmd, map_cmd))
            link.tk.call("bind", lb, "<Motion>", f"+{motion_cmd} %x %y")
            link.tk.call("bind", lb, "<KeyRelease-Up>", f"+{key_cmd}")
            link.tk.call("bind", lb, "<KeyRelease-Down>", f"+{key_cmd}")
            link.tk.call("bind", lb, "<Leave>", f"+{hide_cmd}")
            link.tk.call("bind", lb, "<ButtonRelease-1>", f"+{hide_cmd}")
            link.tk.call("bind", pop, "<Unmap>", f"+{hide_cmd}")
            link.tk.call("bind", pop, "<Map>", f"+{map_cmd}")
            popdown_bound["done"] = True
        except tk.TclError:
            pass

    def on_postcommand():
        hide()
        bind_popdown()
        link.after_idle(widen_popdown)

    link.configure(postcommand=on_postcommand)
    return hide


def create_build_panel(
    root, language, select_highlight, history_path,
    on_build_aspects=None,
    sidebar_build_var=None, on_sidebar_build_toggle=None,
    mercenary_var=None, on_mercenary_toggle=None,
    warplan_var=None, on_warplan_toggle=None,
):
    def tr(zh, en):
        return en if language.get() == "English" else zh

    equipped_overrides = {}
    audit_window = None

    frame = ttk.Frame(root, padding=12, relief="groove")
    dpi_scale = ui_dpi_scale(root)
    try:
        default_linespace = tkfont.nametofont("TkDefaultFont", root=root).metrics("linespace")
    except tk.TclError:
        default_linespace = round(16 * dpi_scale)
    ttk.Style(root).configure(
        "Treeview",
        rowheight=max(round(24 * dpi_scale), default_linespace + round(8 * dpi_scale)),
    )
    localized = []

    def label(widget, zh, en):
        localized.append((widget, zh, en))
        widget.configure(text=tr(zh, en))
        return widget

    frame.columnconfigure(1, weight=1)
    frame.rowconfigure(5, weight=1)
    sources_label = label(ttk.Label(frame, cursor="question_arrow"), "可支持站点", "Supported sites")
    sources_label.grid(row=0, column=0, sticky="w")

    def supported_sources_tip():
        return "\n".join(en if language.get() == "English" else zh for zh, en in SUPPORTED_BUILD_SOURCES)

    attach_hover_tip(sources_label, supported_sources_tip, wrap=round(280 * dpi_scale))
    try:
        saved = json.loads(history_path.read_text(encoding="utf-8"))
        history = {url: title for url, title in saved.items()
                   if isinstance(url, str) and isinstance(title, str)} if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        history = {}
    last_path = history_path.with_name("last-build.json")
    try:
        last_build = json.loads(last_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last_build = {}
    if not isinstance(last_build, dict):
        last_build = {}
    last_url = last_build.get("url")
    if not isinstance(last_url, str) or last_url not in history:
        last_url = next(reversed(history), None)
    active_url = None

    def history_choices():
        return {f"{url}（{' '.join(title.split())}）": url for url, title in history.items()}

    def current_link_url():
        selected = link.get().strip()
        return history_choices().get(selected, selected)

    def persist_history():
        try:
            history_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = history_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(history_path)
        except OSError:
            logging.warning("Could not save imported build history", exc_info=True)

    def persist_last_build():
        try:
            last_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = last_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(last_build, ensure_ascii=False), encoding="utf-8")
            temporary.replace(last_path)
        except OSError:
            logging.warning("Could not save the last build selection", exc_info=True)

    link = ttk.Combobox(frame, values=tuple(history_choices()), width=43)
    link.grid(row=0, column=1, sticky="ew", padx=8)
    show_full_link_on_hover(link)
    if last_url:
        link.set(next(display for display, address in history_choices().items() if address == last_url))
    button = label(ttk.Button(frame, command=lambda: start()), "导入", "Import")
    button.grid(row=0, column=2)
    delete_button = label(ttk.Button(frame, command=lambda: delete_selected_url()), "删除", "Delete")
    delete_button.grid(row=0, column=3, padx=(4, 0))

    def sync_delete_button(*_):
        url = current_link_url()
        if url and (url in history or url == active_url):
            delete_button.state(["!disabled"])
        else:
            delete_button.state(["disabled"])

    def import_on_enter(_event):
        if link.get().strip():
            button.invoke()
        return "break"

    link.bind("<Return>", import_on_enter)
    link.bind("<KP_Enter>", import_on_enter)
    link.bind("<KeyRelease>", sync_delete_button, add="+")
    title = tk.StringVar(value=tr("粘贴构筑链接后按回车或点击导入", "Paste a planner link and press Enter or click Import"))
    ttk.Label(frame, textvariable=title, width=1, anchor="w").grid(
        row=1, column=0, columnspan=2, sticky="ew", pady=8
    )
    options = ttk.Frame(frame)
    options.grid(row=1, column=2, columnspan=2, rowspan=4, sticky="nw", padx=(4, 0))
    pinned = tk.BooleanVar(value=False)
    window = root.winfo_toplevel()

    def sync_topmost(panel_visible=None):
        """Apply Keep-on-top only while the build panel is packed."""
        visible = frame.winfo_manager() if panel_visible is None else bool(panel_visible)
        try:
            window.attributes("-topmost", bool(pinned.get() and visible))
        except tk.TclError:
            pass

    label(ttk.Checkbutton(options, variable=pinned, command=sync_topmost),
          "置顶", "Keep on top").grid(row=0, column=0, columnspan=2, sticky="w")
    frame.sync_topmost = sync_topmost
    highlight = tk.BooleanVar(value=True)
    label(ttk.Checkbutton(options, variable=highlight, command=lambda: render()),
          "高亮技能", "Highlight skills").grid(row=1, column=0, sticky="w", pady=(4, 0), padx=(0, 6))
    highlight_paragon = tk.BooleanVar(value=True)
    label(ttk.Checkbutton(options, variable=highlight_paragon, command=lambda: render()),
          "高亮巅峰盘", "Highlight Paragon").grid(row=1, column=1, sticky="w", pady=(4, 0))
    highlight_mercenary = mercenary_var if mercenary_var is not None else tk.BooleanVar(value=True)

    def _toggle_mercenary():
        if on_mercenary_toggle is not None:
            on_mercenary_toggle()
        render()

    label(ttk.Checkbutton(options, variable=highlight_mercenary, command=_toggle_mercenary),
          "高亮雇佣兵", "Highlight Mercenary").grid(row=2, column=0, sticky="w", pady=(4, 0), padx=(0, 6))
    highlight_warplan = warplan_var if warplan_var is not None else tk.BooleanVar(value=True)

    def _toggle_warplan():
        if on_warplan_toggle is not None:
            on_warplan_toggle()
        render()

    label(ttk.Checkbutton(options, variable=highlight_warplan, command=_toggle_warplan),
          "高亮战争计划", "Highlight War Plans").grid(row=2, column=1, sticky="w", pady=(4, 0))
    sidebar_build = sidebar_build_var if sidebar_build_var is not None else tk.BooleanVar(value=True)

    def _toggle_sidebar_build():
        if on_sidebar_build_toggle is not None:
            on_sidebar_build_toggle()

    label(ttk.Checkbutton(options, variable=sidebar_build, command=_toggle_sidebar_build),
          "侧面板构筑与护身符", "Sidebar gear & talisman").grid(
        row=3, column=0, columnspan=2, sticky="w", pady=(4, 0)
    )
    choices = []
    for row, (zh, en) in enumerate((("构筑变体", "Variant"), ("技能树阶段", "Skill tree step"),
                                    ("巅峰盘阶段", "Paragon step")), 2):
        label(ttk.Label(frame), zh, en).grid(row=row, column=0, sticky="w")
        combo = ttk.Combobox(frame, state="readonly")
        combo.grid(row=row, column=1, sticky="ew", padx=8, pady=2)
        choices.append(combo)
    variant, skill, paragon = choices
    tabs = ttk.Notebook(frame, style=apply_build_notebook_style(root))
    tabs.grid(row=5, column=0, columnspan=4, sticky="nsew", pady=(8, 0))

    intro_tab = ttk.Frame(tabs)
    tabs.add(intro_tab, text=tr("构筑简介", "Intro"))
    intro_tab.columnconfigure(0, weight=1)
    intro_tab.rowconfigure(0, weight=1)
    intro_output = tk.Text(intro_tab, width=52, height=18, wrap="word", state="disabled")
    intro_output.grid(row=0, column=0, sticky="nsew")
    intro_scroll = ttk.Scrollbar(intro_tab, command=intro_output.yview)
    intro_scroll.grid(row=0, column=1, sticky="ns")
    intro_output.configure(yscrollcommand=intro_scroll.set)
    configure_overview_text(intro_output)

    overview_tab = ttk.Frame(tabs)
    tabs.add(overview_tab, text=tr("构筑总览", "Overview"))
    overview_tab.columnconfigure(0, weight=1)
    overview_tab.rowconfigure(0, weight=1)
    output = tk.Text(overview_tab, width=52, height=18, wrap="word", state="disabled")
    output.grid(row=0, column=0, sticky="nsew")
    scroll = ttk.Scrollbar(overview_tab, command=output.yview)
    scroll.grid(row=0, column=1, sticky="ns")
    output.configure(yscrollcommand=scroll.set)
    configure_overview_text(output)

    gear_tab = ttk.Frame(tabs, padding=6)
    tabs.add(gear_tab, text=tr("威能与装备核对", "Aspects & Gear"))
    gear_tab.columnconfigure(0, weight=1)
    gear_tab.rowconfigure(1, weight=1)
    conflict_var = tk.StringVar(value=tr("导入构筑后自动核对威能冲突", "Import a build to check aspect conflicts"))
    conflict_label = tk.Label(gear_tab, textvariable=conflict_var, anchor="w", justify="left", wraplength=round(440 * dpi_scale))
    conflict_label.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))

    gear_columns = ("slot", "name", "kind", "status", "search")
    gear_tree = ttk.Treeview(gear_tab, columns=gear_columns, show="headings", selectmode="browse", height=12)
    gear_column_weights = (50, 141, 64, 66, 104)
    for col, width in zip(gear_columns, gear_column_weights):
        gear_tree.column(col, width=round(width * dpi_scale), minwidth=1, stretch=False, anchor="w")

    def fit_gear_columns(event):
        available = event.width - 2  # Leave room for the Treeview border.
        if available < len(gear_columns):
            return
        weight_total = sum(gear_column_weights)
        running_weight = left = 0
        for col, weight in zip(gear_columns, gear_column_weights):
            running_weight += weight
            right = round(available * running_weight / weight_total)
            gear_tree.column(col, width=max(1, right - left))
            left = right

    gear_tree.bind("<Configure>", fit_gear_columns)
    gear_scroll = ttk.Scrollbar(gear_tab, command=gear_tree.yview)
    gear_tree.configure(yscrollcommand=gear_scroll.set)
    gear_tree.grid(row=1, column=0, sticky="nsew")
    gear_scroll.grid(row=1, column=1, sticky="ns")
    gear_tree.tag_configure("duplicate", foreground="#b42318")
    gear_tree.tag_configure("unique", foreground="#9a5b00")

    gear_actions = ttk.Frame(gear_tab)
    gear_actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
    copy_button = label(ttk.Button(gear_actions), "复制搜索词", "Copy search")
    copy_button.pack(side="left")
    audit_button = label(ttk.Button(gear_actions), "自查身上冲突", "Audit equipped")
    audit_button.pack(side="right")
    copy_hint = tk.StringVar()
    ttk.Label(gear_tab, textvariable=copy_hint, anchor="w").grid(
        row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0)
    )

    executor = ThreadPoolExecutor(max_workers=2)
    profiles, items = [], {}
    row_meta = {}
    request_seq = 0
    pending_callbacks = set()
    deleted_urls = set()

    def refresh_gear_controls(_event=None):
        selected = gear_tree.selection()
        if not selected or selected[0] not in row_meta:
            copy_button.state(["disabled"])
            return
        entry = row_meta[selected[0]]
        if entry["search"]:
            copy_button.state(["!disabled"])
        else:
            copy_button.state(["disabled"])

    def copy_selected_search():
        selected = gear_tree.selection()
        if not selected or selected[0] not in row_meta:
            return
        keyword = row_meta[selected[0]]["search"]
        if not keyword:
            return
        frame.clipboard_clear()
        frame.clipboard_append(keyword)
        copy_hint.set(tr(f"已复制“{keyword}”，可在游戏法典中 Ctrl+V 搜索",
                         f"Copied '{keyword}' for in-game Codex search"))

    copy_button.configure(command=copy_selected_search)
    gear_tree.bind("<<TreeviewSelect>>", refresh_gear_controls)

    def open_slot_audit_dialog():
        nonlocal audit_window
        if audit_window is not None and audit_window.winfo_exists():
            audit_window.deiconify()
            audit_window.lift()
            audit_window.focus_set()
            return
        audit_window = tk.Toplevel(root)
        audit_window.title(tr("已穿戴装备威能自查", "Equipped Aspects Conflict Audit"))
        audit_window.geometry(f"{round(520 * dpi_scale)}x{round(450 * dpi_scale)}")
        audit_window.minsize(round(440 * dpi_scale), round(380 * dpi_scale))
        body = ttk.Frame(audit_window, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=tr("为身上各部位选择或输入当前穿戴的威能，自动检测重复威能冲突：",
                    "Select or type your currently equipped aspect per slot to check duplicates:"),
            wraplength=round(460 * dpi_scale),
        ).pack(anchor="w", pady=(0, 8))

        english = language.get() == "English"
        all_names = sorted(
            {(en if english else zh) for (_nid, zh, en, _t) in ASPECTS.values() if (en if english else zh)}
        )
        default_slots = ("Head", "Torso", "Hands", "Legs", "Feet", "Neck", "Ring1", "Ring2", "MainHand", "OffHand")
        slot_list = []
        if variant.current() >= 0:
            entries, _ = gear_audit(profiles[variant.current()], items)
            slot_list = [e["slot"] for e in entries if not e["is_unique"]]
        if not slot_list:
            slot_list = list(default_slots)

        grid_frame = ttk.Frame(body)
        grid_frame.pack(fill="both", expand=True)
        grid_frame.columnconfigure(1, weight=1)
        slot_vars = {}
        result_var = tk.StringVar()

        def check_audit(*_):
            equipped_overrides.clear()
            counts = {}
            resolved = {}
            for sl, var in slot_vars.items():
                val = var.get().strip()
                if not val:
                    continue
                hit = lookup_aspect(name=val) or lookup_aspect(key=val)
                canon = hit[0] if hit else val.lower()
                disp = (hit[3] if english else hit[2]) if hit else val
                equipped_overrides[sl] = (canon, disp)
                counts[canon] = counts.get(canon, 0) + 1
                resolved[canon] = disp
            dups = [resolved[k] for k, c in counts.items() if c > 1]
            if dups:
                result_var.set(tr("⚠ 检测到重复威能：", "⚠ Duplicate aspects: ") + "、".join(dups))
                result_label.configure(foreground="#b42318")
            else:
                result_var.set(tr("✓ 当前自查槽位无重复威能冲突", "✓ No duplicate equipped aspects"))
                result_label.configure(foreground="#247338")
            render()

        for row_idx, sl in enumerate(slot_list[:12]):
            ttk.Label(grid_frame, text=format_slot_name(sl, english), width=10).grid(
                row=row_idx, column=0, sticky="w", pady=2
            )
            initial = equipped_overrides.get(sl, ("", ""))[1]
            if not initial and variant.current() >= 0:
                entries, _ = gear_audit(profiles[variant.current()], items)
                for e in entries:
                    if e["slot"] == sl and e["is_legendary"]:
                        initial = e["en_name"] if english else e["zh_name"]
                        break
            var = tk.StringVar(master=audit_window, value=initial)
            combo = ttk.Combobox(grid_frame, textvariable=var, values=all_names, width=36)
            combo.grid(row=row_idx, column=1, sticky="ew", padx=(6, 0), pady=2)
            combo.bind("<<ComboboxSelected>>", check_audit)
            combo.bind("<FocusOut>", check_audit)
            combo.bind("<Return>", check_audit)
            slot_vars[sl] = var

        result_label = tk.Label(body, textvariable=result_var, anchor="w", justify="left", wraplength=round(460 * dpi_scale))
        result_label.pack(fill="x", pady=(8, 4))
        btn_row = ttk.Frame(body)
        btn_row.pack(fill="x")
        def clear_audit():
            for var in slot_vars.values():
                var.set("")
            check_audit()

        ttk.Button(btn_row, text=tr("立即检测", "Check now"), command=check_audit).pack(side="right")
        ttk.Button(
            btn_row,
            text=tr("清空自查", "Clear audit"),
            command=clear_audit,
        ).pack(side="right", padx=(0, 6))
        check_audit()

    audit_button.configure(command=open_slot_audit_dialog)

    def render():
        english = language.get() == "English"
        tabs.tab(0, text=tr("构筑简介", "Intro"))
        tabs.tab(1, text=tr("构筑总览", "Overview"))
        tabs.tab(2, text=tr("威能与装备核对", "Aspects & Gear"))
        for col, title_text in zip(
            gear_columns,
            (tr("部位", "Slot"), tr("威能 / 暗金", "Aspect / Item"),
             tr("类型", "Kind"), tr("状态", "Status"), tr("搜索词", "Search")),
        ):
            gear_tree.heading(col, text=title_text)
        gear_tree.delete(*gear_tree.get_children())
        row_meta.clear()

        if variant.current() < 0:
            select_highlight(None)
            if on_build_aspects is not None:
                on_build_aspects(None)
            refresh_gear_controls()
            write_intro_text(
                intro_output,
                [("empty", tr("导入构筑后在此查看构筑简介与攻略说明。", "Import a build to read its introduction and guide notes."))],
            )
            write_overview_text(output, [("empty", tr("导入构筑后在此查看总览。", "Import a build to see the overview."))])
            return
        profile = profiles[variant.current()]
        nodes = profile.get("screenNodes") or ()
        ranks = steps(profile, "skillTree")
        targets = ranks[skill.current()].get("data") if skill.current() >= 0 else None
        skill_targets = targets if highlight.get() and nodes and isinstance(targets, dict) else {}
        boards, board_plan = [], ()
        board_data = None
        if paragon.current() >= 0:
            board_data = steps(profile, "paragon")[paragon.current()].get("data")
        if highlight_paragon.get() and isinstance(board_data, list):
            boards = [b["screenBoard"] for b in board_data if isinstance(b, dict) and "screenBoard" in b]
            board_plan = format_paragon_plan(board_data, english=english)
        mercenary_target = profile.get("mercenary") if highlight_mercenary.get() else None
        warplan_targets = tuple(profile.get("war_plans") or ()) if highlight_warplan.get() else ()
        has_any_highlight = bool(skill_targets or boards or board_plan or mercenary_target or warplan_targets)
        select_highlight(
            (nodes, skill_targets, boards, board_plan, mercenary_target, warplan_targets)
            if has_any_highlight else None
        )

        entries, duplicates = gear_audit(profile, items)
        keys, nids, names = build_aspect_targets(profile, items)
        slot_zh, slot_en, unique_names = build_gear_targets(profile, items)
        dup_names = []
        for idx, entry in enumerate(entries):
            aspect_key = entry["aspect_key"]
            disp_name = (entry["en_name"] if english else entry["zh_name"]) or entry["name"]
            search_kw = entry["search_en"] if english else entry["search_zh"]
            if entry["is_unique"]:
                kind_lbl = tr("暗金", "Unique")
                status_lbl = tr("暗金装备", "Unique")
                tag = ("unique",)
            elif entry["is_legendary"]:
                kind_lbl = tr("传奇威能", "Aspect")
                if entry["duplicate"]:
                    status_lbl = tr("⚠ 威能重复", "⚠ Duplicate")
                    tag = ("duplicate",)
                    if disp_name not in dup_names:
                        dup_names.append(disp_name)
                else:
                    status_lbl = "-"
                    tag = ()
            else:
                kind_lbl = tr("散件", "Rare/Gear")
                status_lbl = "-"
                tag = ()
            iid = f"slot-{idx}"
            gear_tree.insert(
                "", "end", iid=iid,
                values=(format_slot_name(entry.get("itemType") or entry["slot"], english), disp_name, kind_lbl, status_lbl, search_kw),
                tags=tag,
            )
            row_meta[iid] = {"aspect_key": aspect_key if entry["is_legendary"] else "", "search": search_kw}

        # Include any manual equipped slot overrides in duplicate detection.
        if equipped_overrides:
            counts = {}
            names_map = {}
            for canon, disp in equipped_overrides.values():
                counts[canon] = counts.get(canon, 0) + 1
                names_map[canon] = disp
            for canon, count in counts.items():
                if count > 1 and names_map[canon] not in dup_names:
                    dup_names.append(names_map[canon])

        if dup_names:
            conflict_var.set(tr("⚠ 重复威能冲突：", "⚠ Duplicate aspect conflict: ") + "、".join(dup_names))
            conflict_label.configure(foreground="#b42318")
        elif entries:
            conflict_var.set(tr("✓ 构筑威能无重复冲突", "✓ No duplicate aspect conflicts"))
            conflict_label.configure(foreground="#247338")
        else:
            conflict_var.set(tr("该构筑未包含装备威能条目", "No aspect gear slots in this build"))
            conflict_label.configure(foreground="#444444")

        if on_build_aspects is not None:
            on_build_aspects({
                "keys": keys,
                "nids": nids,
                "names": names,
                "slot_affixes_zh": slot_zh,
                "slot_affixes_en": slot_en,
                "uniques": unique_names,
                "duplicates": tuple(dup_names),
                "sidebar_panel_zh": build_sidebar_panel_data(profile, items, english=False),
                "sidebar_panel_en": build_sidebar_panel_data(profile, items, english=True),
            })
        refresh_gear_controls()

        skill_data = targets if isinstance(targets, dict) else None
        if skill.current() < 0:
            skill_data = None
        write_intro_text(
            intro_output,
            build_intro_segments(profile, english=english),
        )
        write_overview_text(
            output,
            build_overview_segments(
                profile,
                items,
                english=english,
                skill_data=skill_data,
                paragon_data=board_data if isinstance(board_data, list) else None,
            ),
        )

    def select_variant():
        profile = profiles[variant.current()]
        for combo, field in ((skill, "skillTree"), (paragon, "paragon")):
            entries = steps(profile, field)
            combo.configure(values=[step.get("name") or str(i) for i, step in enumerate(entries, 1)])
            combo.set("")
            if entries:
                combo.current(0)
        render()
        if active_url:
            variants_map = last_build.get("variants")
            if not isinstance(variants_map, dict):
                variants_map = {}
            variants_map[active_url] = variant.get()
            last_build.update(url=active_url, variant=variant.get(), variants=variants_map)
            persist_last_build()

    variant.bind("<<ComboboxSelected>>", lambda _: select_variant())
    for combo in (skill, paragon):
        combo.bind("<<ComboboxSelected>>", lambda _: render())

    def refresh_language(*_):
        for widget, zh, en in localized:
            widget.configure(text=tr(zh, en))
        if not profiles and not pending_callbacks:
            title.set(tr("粘贴构筑链接后按回车或点击导入", "Paste a planner link and press Enter or click Import"))
        render()

    trace = language.trace_add("write", refresh_language)

    def apply_loaded_build(url, name, loaded_profiles, loaded_items, *, status_suffix="", update_history=True):
        nonlocal profiles, items, active_url
        same_url = url == active_url
        current_variant_name = variant.get() if same_url else None
        profiles, items, active_url = loaded_profiles, loaded_items, url
        clean_name = " ".join(str(name).split())
        title.set(f"{clean_name}{status_suffix}")
        if update_history:
            history[url] = str(name)
            persist_history()
            choices_map = history_choices()
            link.configure(values=tuple(choices_map))
            display = next((disp for disp, addr in choices_map.items() if addr == url), url)
            link.set(display)
        variant.configure(values=[profile.get("name") or str(i) for i, profile in enumerate(profiles, 1)])
        names = tuple(variant.cget("values"))
        variants_map = last_build.get("variants") if isinstance(last_build.get("variants"), dict) else {}
        preferred = current_variant_name or variants_map.get(url) or (
            last_build.get("variant") if url == last_build.get("url") else None
        )
        default_idx = next((i for i, profile in enumerate(profiles) if profile.get("_default")), 0)
        if names:
            variant.current(names.index(preferred) if preferred in names else default_idx)
            select_variant()
        else:
            variant.set("")
            render()
        sync_delete_button()

    def clear_loaded_build(message):
        nonlocal profiles, items, active_url
        profiles, items, active_url = [], {}, None
        for combo in (variant, skill, paragon):
            combo.configure(values=())
            combo.set("")
        title.set(message)
        render()

    def delete_selected_url():
        nonlocal request_seq
        url = current_link_url()
        if not url:
            return
        request_seq += 1
        deleted_urls.add(url)
        button.state(["!disabled"])
        removed_history = history.pop(url, None) is not None
        delete_cached_build(history_path, url)
        if removed_history:
            persist_history()
        variants_map = last_build.get("variants")
        if isinstance(variants_map, dict) and url in variants_map:
            variants_map.pop(url, None)
        if last_build.get("url") == url:
            last_build.pop("url", None)
            last_build.pop("variant", None)
        persist_last_build()
        choices_map = history_choices()
        link.configure(values=tuple(choices_map))
        link.set("")
        if active_url == url:
            clear_loaded_build(tr("已删除该构筑链接及本地缓存", "Removed build URL and local cache"))
        elif removed_history:
            title.set(tr("已删除该构筑链接及本地缓存", "Removed build URL and local cache"))
        sync_delete_button()

    def start(auto_startup=False):
        nonlocal request_seq
        url = current_link_url()
        if not url:
            return
        deleted_urls.discard(url)
        request_seq += 1
        my_seq = request_seq
        cached = load_cached_build(history_path, url)
        has_cache = cached is not None
        if has_cache:
            c_name, c_profiles, c_items = cached
            apply_loaded_build(
                url,
                c_name,
                c_profiles,
                c_items,
                status_suffix=tr("（本地缓存 · 正在更新…）", " (cached · refreshing…)"),
                update_history=url in history,
            )
        from planner_import import BrowserImportError, browser_build_host
        is_browser_site = bool(browser_build_host(url))
        # On startup auto-restore of a cached WebView2 build, avoid popping up a Cloudflare window unsolicited.
        if has_cache and is_browser_site and auto_startup:
            c_name, _, _ = cached
            title.set(" ".join(str(c_name).split()) + tr("（本地缓存）", " (cached)"))
            sync_delete_button()
            return
        if not has_cache:
            button.state(["disabled"])
            if is_browser_site:
                title.set(tr(
                    "请在弹出的窗口完成验证，看到构筑后点击「读取构筑」。",
                    "Complete the check in the popup, then choose Read build.",
                ))
            else:
                title.set(tr("正在导入…", "Importing…"))
        future = executor.submit(fetch_build, url)

        def finish():
            pending_callbacks.discard(cb_id_box[0])
            if not future.done():
                cb_id_box[0] = frame.after(80, finish)
                pending_callbacks.add(cb_id_box[0])
                return
            if my_seq == request_seq:
                button.state(["!disabled"])
            try:
                name, new_profiles, new_items = future.result()
            except BrowserImportError as exc:
                if my_seq == request_seq:
                    if has_cache:
                        c_name, _, _ = cached
                        title.set(" ".join(str(c_name).split()) + tr("（本地缓存 · 未更新）", " (cached · not refreshed)"))
                    else:
                        title.set(tr(exc.zh, exc.en))
                return
            except Exception:
                logging.exception("Build import failed for %s", url)
                if my_seq == request_seq:
                    if has_cache:
                        c_name, _, _ = cached
                        title.set(" ".join(str(c_name).split()) + tr("（本地缓存 · 更新失败）", " (cached · refresh failed)"))
                    else:
                        title.set(tr("导入失败，请检查网络和构筑链接。",
                                     "Import failed. Check your connection and planner link."))
                return
            if url in deleted_urls:
                return
            save_cached_build(history_path, url, name, new_profiles, new_items)
            if my_seq != request_seq:
                if url in history:
                    history[url] = str(name)
                    persist_history()
                return
            apply_loaded_build(url, name, new_profiles, new_items, status_suffix="", update_history=True)

        cb_id_box = [None]
        cb_id_box[0] = frame.after(80, finish)
        pending_callbacks.add(cb_id_box[0])

    def on_link_selected(_event=None):
        sync_delete_button()
        start(auto_startup=False)

    link.bind("<<ComboboxSelected>>", on_link_selected, add="+")

    def close(event):
        if event.widget is frame:
            for cb_id in list(pending_callbacks):
                try:
                    frame.after_cancel(cb_id)
                except tk.TclError:
                    pass
            pending_callbacks.clear()
            language.trace_remove("write", trace)
            select_highlight(None)
            if on_build_aspects is not None:
                on_build_aspects(None)
            executor.shutdown(wait=False, cancel_futures=True)

    frame.bind("<Destroy>", close)
    sync_delete_button()
    if last_url:
        init_cb = frame.after_idle(lambda: start(auto_startup=True))
        pending_callbacks.add(init_cb)
    return frame
