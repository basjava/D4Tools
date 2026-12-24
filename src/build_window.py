"""Embedded build reference panel with background planner imports."""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import re
import tkinter as tk
from tkinter import font as tkfont, ttk

from aspects_data import (
    ASPECTS,
    clean_aspect_search,
    lookup_aspect,
)
from builds import (
    SUPPORTED_BUILD_SOURCES,
    build_already_imported,
    build_aspect_targets,
    build_gear_targets,
    build_sidebar_panel_data,
    fetch_build,
    format_paragon_plan,
    gear_audit,
    gear_targets,
    steps,
)
from overview_labels import localized_overview_label
from res_scale import ui_dpi_scale
from mercenary import resolve_mercenary_source
from mercenary_panel import MercenaryPanel
from warplan import resolve_warplan_source
from warplan_panel import WarplanPanel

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
    widget.tag_configure("item", lmargin1=14, lmargin2=28, spacing1=1)
    widget.tag_configure("muted", foreground="#667085", lmargin1=14, lmargin2=28, spacing1=1)
    widget.tag_configure("empty", foreground="#98a2b3", spacing1=8)


def _overview_name(profile, raw, english, catalog_key):
    labels = (profile.get("overviewLabels") or {}).get(catalog_key) or {}
    return localized_overview_label(raw, labels, english=english) or humanize_build_label(raw)


def _overview_talisman_names(profile, english):
    names = []
    for entry in profile.get("talismans_data") or ():
        if not isinstance(entry, dict) or not entry.get("key"):
            continue
        label = (entry.get("en") if english else entry.get("zh")) or entry.get("key")
        names.append(str(label))
    if names:
        return names
    return [
        _overview_name(profile, value, english, "skills")
        for value in (profile.get("talismans") or ())
        if value
    ]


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

    skills = [
        _overview_name(profile, name, english, "skills")
        for name in (profile.get("skillBar") or ())
        if isinstance(name, str) and name
    ]
    section(tr("技能栏", "Skill bar"))
    if skills:
        for idx, name in enumerate(skills, 1):
            item(f"{idx}. {name}")
    else:
        item(tr("（未配置）", "(none)"), muted=True)

    spec_values = [
        _overview_name(profile, value, english, "expertise")
        for value in (profile.get("specialization") or ())
        if value
    ]
    if spec_values:
        section(tr("专精", "Specialization"))
        for value in spec_values:
            item(value)

    talisman_values = _overview_talisman_names(profile, english)
    if talisman_values:
        section(tr("护身符", "Talismans"))
        for value in talisman_values:
            item(value)

    if isinstance(skill_data, dict) and skill_data:
        section(tr("技能节点 / 点数", "Skill nodes / ranks"))
        ranked = [
            (_overview_name(profile, node, english, "skills"), int(rank))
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

    section(tr("关注的威能与暗金", "Tracked aspects & uniques"))
    gear_rows = list(gear_targets(profile, items))
    if gear_rows:
        for slot, name, base, power in gear_rows:
            slot_label = format_slot_name(slot, english)
            title = humanize_build_label(name) or humanize_build_label(base) or str(name)
            detail = humanize_build_label(base) if base and base != name else ""
            suffix = f" · #{power}" if power else ""
            title_has_cjk = bool(re.search(r"[\u4e00-\u9fff]", title))
            detail_has_cjk = bool(re.search(r"[\u4e00-\u9fff]", detail))
            show_detail = bool(detail) and detail.lower() != title.lower() and (detail_has_cjk or not title_has_cjk)
            if show_detail:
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
    attach_hover_tip(link, link.get, delay_ms=350, extra_hide=("<KeyPress>",))


def create_build_panel(root, language, select_highlight, history_path,
                       on_build_aspects=None):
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

    link = ttk.Combobox(frame, values=tuple(history_choices()), width=43)
    link.grid(row=0, column=1, sticky="ew", padx=8)
    show_full_link_on_hover(link)
    if last_url:
        link.set(next(display for display, address in history_choices().items() if address == last_url))
    button = ttk.Button(frame, command=lambda: start(refresh=True))
    button.grid(row=0, column=2)
    title = tk.StringVar(value=tr("粘贴构筑链接后点击导入", "Paste a planner link, then import"))
    ttk.Label(frame, textvariable=title, width=1, anchor="w").grid(
        row=1, column=0, columnspan=2, sticky="ew", pady=8
    )
    options = ttk.Frame(frame)
    options.grid(row=1, column=2, rowspan=3, sticky="nw", padx=(4, 0))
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
          "置顶", "Keep on top").pack(anchor="w")
    frame.sync_topmost = sync_topmost
    highlight = tk.BooleanVar(value=True)
    label(ttk.Checkbutton(options, variable=highlight, command=lambda: render()),
          "高亮技能", "Highlight skills").pack(anchor="w", pady=(4, 0))
    highlight_paragon = tk.BooleanVar(value=True)
    label(ttk.Checkbutton(options, variable=highlight_paragon, command=lambda: render()),
          "高亮巅峰盘", "Highlight Paragon").pack(anchor="w", pady=(4, 0))
    choices = []
    for row, (zh, en) in enumerate((("构筑变体", "Variant"), ("技能树阶段", "Skill tree step"),
                                    ("巅峰盘阶段", "Paragon step")), 2):
        label(ttk.Label(frame), zh, en).grid(row=row, column=0, sticky="w")
        combo = ttk.Combobox(frame, state="readonly")
        combo.grid(row=row, column=1, sticky="ew", padx=8, pady=2)
        choices.append(combo)
    variant, skill, paragon = choices
    tabs = ttk.Notebook(frame, style=apply_build_notebook_style(root))
    tabs.grid(row=5, column=0, columnspan=3, sticky="nsew", pady=(8, 0))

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

    warplan_panel = WarplanPanel(tabs, dpi_scale=dpi_scale, tr=tr)
    mercenary_panel = MercenaryPanel(tabs, dpi_scale=dpi_scale, tr=tr)

    executor = ThreadPoolExecutor(max_workers=1)
    profiles, items = [], {}
    row_meta = {}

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
        tabs.tab(0, text=tr("构筑总览", "Overview"))
        tabs.tab(1, text=tr("威能与装备核对", "Aspects & Gear"))
        warplan_panel.set_tab_text(tabs)
        mercenary_panel.set_tab_text(tabs)
        for col, title_text in zip(
            gear_columns,
            (tr("部位", "Slot"), tr("威能 / 暗金", "Aspect / Item"),
             tr("类型", "Kind"), tr("状态", "Status"), tr("搜索词", "Search")),
        ):
            gear_tree.heading(col, text=title_text)
        gear_tree.delete(*gear_tree.get_children())
        row_meta.clear()

        if variant.current() < 0:
            if on_build_aspects is not None:
                on_build_aspects(None)
            refresh_gear_controls()
            warplan_panel.render(None, english=english, imported=False)
            mercenary_panel.render(None, english=english, imported=False)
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
        select_highlight((nodes, skill_targets, boards, board_plan) if skill_targets or boards or board_plan else None)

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
        warplan_profile, inherited_from = resolve_warplan_source(profiles, variant.current())
        warplan_panel.render(
            warplan_profile, english=english, imported=True, inherited_from=inherited_from,
        )
        mercenary_profile, mercenary_inherited = resolve_mercenary_source(profiles, variant.current())
        mercenary_panel.render(
            mercenary_profile, english=english, imported=True, inherited_from=mercenary_inherited,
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
            last_build.update(url=active_url, variant=variant.get())
            try:
                temporary = last_path.with_suffix(".tmp")
                temporary.write_text(json.dumps(last_build, ensure_ascii=False), encoding="utf-8")
                temporary.replace(last_path)
            except OSError:
                logging.warning("Could not save the last build selection", exc_info=True)

    variant.bind("<<ComboboxSelected>>", lambda _: select_variant())
    for combo in (skill, paragon):
        combo.bind("<<ComboboxSelected>>", lambda _: render())
    pending_callback = None

    def current_import_url():
        selected = link.get().strip()
        return history_choices().get(selected, selected)

    def refresh_import_button_label(*_):
        url = current_import_url()
        imported = tuple(history) + ((active_url,) if active_url else ())
        if url and build_already_imported(url, imported):
            button.configure(text=tr("重新导入", "Re-import"))
        else:
            button.configure(text=tr("导入", "Import"))

    def refresh_language(*_):
        for widget, zh, en in localized:
            widget.configure(text=tr(zh, en))
        refresh_import_button_label()
        if not profiles and pending_callback is None:
            title.set(tr("粘贴构筑链接后点击导入", "Paste a planner link, then import"))
        render()

    trace = language.trace_add("write", refresh_language)
    link.bind("<<ComboboxSelected>>", refresh_import_button_label)
    link.bind("<KeyRelease>", refresh_import_button_label)
    link.bind("<FocusOut>", refresh_import_button_label)
    refresh_import_button_label()

    def start(refresh=True):
        nonlocal pending_callback
        url = current_import_url()
        button.state(["disabled"])
        from planner_import import BrowserImportError, browser_build_host
        if browser_build_host(url):
            title.set(tr(
                "请在弹出的窗口完成验证，看到构筑后点击「读取构筑」。",
                "Complete the check in the popup, then choose Read build.",
            ))
        else:
            title.set(tr("正在重新导入…", "Reloading…") if refresh and build_already_imported(
                url, tuple(history) + ((active_url,) if active_url else ())
            ) else tr("正在导入…", "Importing…"))
        future = executor.submit(fetch_build, url, refresh)

        def finish():
            nonlocal profiles, items, pending_callback, active_url
            if not future.done():
                pending_callback = frame.after(80, finish)
                return
            pending_callback = None
            button.state(["!disabled"])
            try:
                name, profiles, items = future.result()
            except BrowserImportError as exc:
                title.set(tr(exc.zh, exc.en))
                return
            except Exception:
                logging.exception("Build import failed for %s", url)
                title.set(tr("导入失败，请检查网络和构筑链接。",
                             "Import failed. Check your connection and planner link."))
                return
            title.set(" ".join(str(name).split()))
            history[url] = str(name)
            link.configure(values=tuple(history_choices()))
            link.set(next(display for display, address in history_choices().items() if address == url))
            try:
                temporary = history_path.with_suffix(".tmp")
                temporary.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
                temporary.replace(history_path)
            except OSError:
                logging.warning("Could not save imported build history", exc_info=True)
            variant.configure(values=[profile.get("name") or str(i) for i, profile in enumerate(profiles, 1)])
            names = tuple(variant.cget("values"))
            restored = last_build.get("variant") if url == last_build.get("url") else None
            active_url = url
            default_idx = next((i for i, profile in enumerate(profiles) if profile.get("_default")), 0)
            variant.current(names.index(restored) if restored in names else default_idx)
            refresh_import_button_label()
            select_variant()

        pending_callback = frame.after(80, finish)

    def close(event):
        if event.widget is frame:
            if pending_callback is not None:
                frame.after_cancel(pending_callback)
            language.trace_remove("write", trace)
            select_highlight(None)
            if on_build_aspects is not None:
                on_build_aspects(None)
            executor.shutdown(wait=False, cancel_futures=True)

    frame.bind("<Destroy>", close)
    if last_url:
        pending_callback = frame.after_idle(lambda: start(refresh=False))
    return frame
