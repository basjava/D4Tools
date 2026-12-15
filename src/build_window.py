"""Embedded build reference panel with background planner imports."""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import re
import tkinter as tk
from tkinter import font as tkfont, ttk

import customtkinter as ctk

from aspects_data import (
    ASPECTS,
    clean_aspect_search,
    load_unlocked_aspects,
    lookup_aspect,
    save_unlocked_aspects,
)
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
from ui_theme import COLORS, IndexedCombo, fit_widget, set_enabled, text_width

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
    "12": ("副手", "Off-Hand"),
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


def format_slot_name(slot, english):
    zh, en = SLOT_LABELS.get(str(slot).strip().lower(), (str(slot), str(slot)))
    return en if english else zh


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
                       unlocked_path=None, on_build_aspects=None):
    def tr(zh, en):
        return en if language.get() == "English" else zh

    unlocked_path = unlocked_path or history_path.with_name("unlocked-aspects.json")
    unlocked_aspects = load_unlocked_aspects(unlocked_path)
    equipped_overrides = {}
    audit_window = None

    frame = ctk.CTkFrame(root, fg_color=COLORS["panel"], corner_radius=12, border_width=1, border_color=COLORS["border"])
    dpi_scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
    try:
        default_linespace = tkfont.nametofont("TkDefaultFont", root=root).metrics("linespace")
    except tk.TclError:
        default_linespace = round(16 * dpi_scale)
    ttk.Style(root).configure(
        "Treeview",
        rowheight=max(round(24 * dpi_scale), default_linespace + round(8 * dpi_scale)),
    )
    localized = []
    combo_kwargs = dict(
        fg_color=COLORS["entry"],
        border_color=COLORS["border"],
        button_color=COLORS["border"],
        button_hover_color=COLORS["accent"],
        dropdown_fg_color=COLORS["panel_alt"],
        dropdown_hover_color=COLORS["border"],
        text_color=COLORS["text"],
        height=30,
    )

    def label(widget, zh, en):
        localized.append((widget, zh, en))
        text = tr(zh, en)
        widget.configure(text=text)
        fit_widget(widget, text, min_width=96, pad=36)
        return widget

    def make_check(parent, variable, command, zh, en):
        text = tr(zh, en)
        box = ctk.CTkCheckBox(
            parent,
            text=text,
            variable=variable,
            command=command,
            onvalue=True,
            offvalue=False,
            width=text_width(text, min_width=140, pad=56),
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            border_color=COLORS["border"],
            checkmark_color=COLORS["bg"],
            text_color=COLORS["text"],
        )
        localized.append((box, zh, en))
        return box

    body = ctk.CTkFrame(frame, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=14, pady=14)
    body.columnconfigure(1, weight=1)
    body.rowconfigure(5, weight=1)
    sources_label = label(
        ctk.CTkLabel(body, text="", text_color=COLORS["muted"], cursor="question_arrow"),
        "可支持站点",
        "Supported sites",
    )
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

    link = IndexedCombo(ctk.CTkComboBox(body, values=list(history_choices()) or [""], width=420, **combo_kwargs))
    link.widget.grid(row=0, column=1, sticky="ew", padx=8)
    show_full_link_on_hover(link)
    if last_url:
        link.set(next(display for display, address in history_choices().items() if address == last_url))
    button = label(
        ctk.CTkButton(
            body,
            command=lambda: start(),
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["bg"],
            height=30,
            width=96,
        ),
        "导入",
        "Import",
    )
    button.grid(row=0, column=2)
    title = tk.StringVar(value=tr("粘贴构筑链接后点击导入", "Paste a planner link, then import"))
    ctk.CTkLabel(body, textvariable=title, anchor="w", text_color=COLORS["text"]).grid(
        row=1, column=0, columnspan=2, sticky="ew", pady=8
    )
    options = ctk.CTkFrame(body, fg_color="transparent")
    options.grid(row=1, column=2, rowspan=3, sticky="nw", padx=(4, 0))
    pinned = tk.BooleanVar(value=False)
    make_check(options, pinned, lambda: root.attributes("-topmost", pinned.get()), "置顶", "Keep on top").pack(anchor="w")
    highlight = tk.BooleanVar(value=True)
    make_check(options, highlight, lambda: render(), "高亮技能", "Highlight skills").pack(anchor="w", pady=(6, 0))
    highlight_paragon = tk.BooleanVar(value=True)
    make_check(options, highlight_paragon, lambda: render(), "高亮巅峰盘", "Highlight Paragon").pack(anchor="w", pady=(6, 0))
    choices = []
    for row, (zh, en) in enumerate((("构筑变体", "Variant"), ("技能树阶段", "Skill tree step"),
                                    ("巅峰盘阶段", "Paragon step")), 2):
        label(ctk.CTkLabel(body, text="", text_color=COLORS["muted"]), zh, en).grid(row=row, column=0, sticky="w")
        combo = IndexedCombo(
            ctk.CTkComboBox(body, values=[""], width=420, state="readonly", **combo_kwargs)
        )
        combo.widget.grid(row=row, column=1, sticky="ew", padx=8, pady=3)
        choices.append(combo)
    variant, skill, paragon = choices
    tab_names = [tr("构筑总览", "Overview"), tr("威能与装备核对", "Aspects & Gear")]
    tabs = ctk.CTkTabview(
        body,
        width=560,
        height=380,
        fg_color=COLORS["panel_alt"],
        segmented_button_fg_color=COLORS["panel"],
        segmented_button_selected_color=COLORS["accent"],
        segmented_button_selected_hover_color=COLORS["accent_hover"],
        segmented_button_unselected_color=COLORS["panel"],
        segmented_button_unselected_hover_color=COLORS["border"],
        text_color=COLORS["text"],
    )
    tabs.grid(row=5, column=0, columnspan=3, sticky="nsew", pady=(10, 0))
    overview_tab = tabs.add(tab_names[0])
    overview_tab.grid_columnconfigure(0, weight=1)
    overview_tab.grid_rowconfigure(0, weight=1)
    output = ctk.CTkTextbox(
        overview_tab,
        width=520,
        height=280,
        fg_color=COLORS["entry"],
        text_color=COLORS["text"],
        border_color=COLORS["border"],
        border_width=1,
        wrap="word",
    )
    output.grid(row=0, column=0, sticky="nsew")
    output.configure(state="disabled")

    gear_tab = tabs.add(tab_names[1])
    gear_tab.grid_columnconfigure(0, weight=1)
    gear_tab.grid_rowconfigure(1, weight=1)
    conflict_var = tk.StringVar(value=tr("导入构筑后自动核对威能冲突", "Import a build to check aspect conflicts"))
    conflict_label = ctk.CTkLabel(
        gear_tab,
        textvariable=conflict_var,
        anchor="w",
        justify="left",
        wraplength=round(440 * dpi_scale),
        text_color=COLORS["muted"],
    )
    conflict_label.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))

    gear_columns = ("slot", "name", "kind", "status", "search")
    tree_host = tk.Frame(gear_tab, bg=COLORS["panel_alt"], highlightthickness=0)
    tree_host.grid(row=1, column=0, sticky="nsew")
    tree_host.grid_columnconfigure(0, weight=1)
    tree_host.grid_rowconfigure(0, weight=1)
    gear_tree = ttk.Treeview(tree_host, columns=gear_columns, show="headings", selectmode="browse", height=12)
    for col, width in zip(gear_columns, (68, 165, 76, 92, 105)):
        gear_tree.column(col, width=round(width * dpi_scale), minwidth=round(55 * dpi_scale), anchor="w")
    gear_scroll = ttk.Scrollbar(tree_host, command=gear_tree.yview)
    gear_tree.configure(yscrollcommand=gear_scroll.set)
    gear_tree.grid(row=0, column=0, sticky="nsew")
    gear_scroll.grid(row=0, column=1, sticky="ns")
    gear_tree.tag_configure("duplicate", foreground=COLORS["danger"])
    gear_tree.tag_configure("unlocked", foreground=COLORS["success"])
    gear_tree.tag_configure("unique", foreground="#d4a017")

    gear_actions = ctk.CTkFrame(gear_tab, fg_color="transparent")
    gear_actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
    copy_button = label(
        ctk.CTkButton(
            gear_actions,
            fg_color=COLORS["panel"],
            hover_color=COLORS["border"],
            text_color=COLORS["text"],
            border_width=1,
            border_color=COLORS["border"],
            width=120,
        ),
        "复制搜索词",
        "Copy search",
    )
    copy_button.pack(side="left")
    unlock_button = label(
        ctk.CTkButton(
            gear_actions,
            fg_color=COLORS["panel"],
            hover_color=COLORS["border"],
            text_color=COLORS["text"],
            border_width=1,
            border_color=COLORS["border"],
            width=120,
        ),
        "标记已解锁",
        "Mark unlocked",
    )
    unlock_button.pack(side="left", padx=(6, 0))
    audit_button = label(
        ctk.CTkButton(
            gear_actions,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["bg"],
            width=140,
        ),
        "自查身上冲突",
        "Audit equipped",
    )
    audit_button.pack(side="right")
    copy_hint = tk.StringVar()
    ctk.CTkLabel(gear_tab, textvariable=copy_hint, anchor="w", text_color=COLORS["muted"]).grid(
        row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0)
    )

    executor = ThreadPoolExecutor(max_workers=1)
    profiles, items = [], {}
    row_meta = {}

    def refresh_gear_controls(_event=None):
        selected = gear_tree.selection()
        if not selected or selected[0] not in row_meta:
            set_enabled(copy_button, False)
            set_enabled(unlock_button, False)
            return
        entry = row_meta[selected[0]]
        set_enabled(copy_button, bool(entry["search"]))
        if entry["aspect_key"]:
            set_enabled(unlock_button, True)
            is_unlocked = entry["aspect_key"] in unlocked_aspects
            unlock_text = tr("取消解锁", "Unmark") if is_unlocked else tr("标记已解锁", "Mark unlocked")
            unlock_button.configure(text=unlock_text)
            fit_widget(unlock_button, unlock_text, min_width=96, pad=36)
        else:
            set_enabled(unlock_button, False)
            unlock_text = tr("标记已解锁", "Mark unlocked")
            unlock_button.configure(text=unlock_text)
            fit_widget(unlock_button, unlock_text, min_width=96, pad=36)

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

    def toggle_selected_unlock(_event=None):
        selected = gear_tree.selection()
        if not selected or selected[0] not in row_meta:
            return
        aspect_key = row_meta[selected[0]]["aspect_key"]
        if not aspect_key:
            return
        if aspect_key in unlocked_aspects:
            unlocked_aspects.remove(aspect_key)
        else:
            unlocked_aspects.add(aspect_key)
        save_unlocked_aspects(unlocked_path, unlocked_aspects)
        render()

    copy_button.configure(command=copy_selected_search)
    unlock_button.configure(command=toggle_selected_unlock)
    gear_tree.bind("<<TreeviewSelect>>", refresh_gear_controls)
    gear_tree.bind("<Double-1>", toggle_selected_unlock)

    def open_slot_audit_dialog():
        nonlocal audit_window
        if audit_window is not None and audit_window.winfo_exists():
            audit_window.deiconify()
            audit_window.lift()
            audit_window.focus_set()
            return
        audit_window = ctk.CTkToplevel(root)
        audit_window.title(tr("已穿戴装备威能自查", "Equipped Aspects Conflict Audit"))
        audit_window.geometry(f"{round(520 * dpi_scale)}x{round(450 * dpi_scale)}")
        audit_window.minsize(round(440 * dpi_scale), round(380 * dpi_scale))
        audit_window.configure(fg_color=COLORS["bg"])
        audit_body = ctk.CTkFrame(audit_window, fg_color="transparent")
        audit_body.pack(fill="both", expand=True, padx=14, pady=14)
        ctk.CTkLabel(
            audit_body,
            text=tr("为身上各部位选择或输入当前穿戴的威能，自动检测重复威能冲突：",
                    "Select or type your currently equipped aspect per slot to check duplicates:"),
            wraplength=round(460 * dpi_scale),
            anchor="w",
            justify="left",
            text_color=COLORS["text"],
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

        grid_frame = ctk.CTkScrollableFrame(audit_body, fg_color=COLORS["panel"], corner_radius=8)
        grid_frame.pack(fill="both", expand=True)
        grid_frame.grid_columnconfigure(1, weight=1)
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
                result_label.configure(text_color=COLORS["danger"])
            else:
                result_var.set(tr("✓ 当前自查槽位无重复威能冲突", "✓ No duplicate equipped aspects"))
                result_label.configure(text_color=COLORS["success"])
            render()

        for row_idx, sl in enumerate(slot_list[:12]):
            ctk.CTkLabel(
                grid_frame,
                text=format_slot_name(sl, english),
                width=70,
                anchor="w",
                text_color=COLORS["muted"],
            ).grid(row=row_idx, column=0, sticky="w", pady=2)
            initial = equipped_overrides.get(sl, ("", ""))[1]
            if not initial and variant.current() >= 0:
                entries, _ = gear_audit(profiles[variant.current()], items)
                for e in entries:
                    if e["slot"] == sl and e["is_legendary"]:
                        initial = e["en_name"] if english else e["zh_name"]
                        break
            var = tk.StringVar(master=audit_window, value=initial)
            combo = ctk.CTkComboBox(
                grid_frame,
                variable=var,
                values=all_names or [""],
                width=round(320 * dpi_scale),
                command=lambda _v: check_audit(),
                **combo_kwargs,
            )
            combo.grid(row=row_idx, column=1, sticky="ew", padx=(6, 0), pady=2)
            combo.bind("<FocusOut>", check_audit)
            combo.bind("<Return>", check_audit)
            slot_vars[sl] = var

        result_label = ctk.CTkLabel(
            audit_body,
            textvariable=result_var,
            anchor="w",
            justify="left",
            wraplength=round(460 * dpi_scale),
            text_color=COLORS["muted"],
        )
        result_label.pack(fill="x", pady=(8, 4))
        btn_row = ctk.CTkFrame(audit_body, fg_color="transparent")
        btn_row.pack(fill="x")
        ctk.CTkButton(
            btn_row,
            text=tr("立即检测", "Check now"),
            command=check_audit,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["bg"],
        ).pack(side="right")
        ctk.CTkButton(
            btn_row,
            text=tr("清空自查", "Clear audit"),
            command=lambda: [v.set("") for v in slot_vars.values()] or check_audit(),
            fg_color=COLORS["panel"],
            hover_color=COLORS["border"],
            text_color=COLORS["text"],
            border_width=1,
            border_color=COLORS["border"],
        ).pack(side="right", padx=(0, 6))
        check_audit()

    audit_button.configure(command=open_slot_audit_dialog)

    def render():
        english = language.get() == "English"
        new_tab_names = [tr("构筑总览", "Overview"), tr("威能与装备核对", "Aspects & Gear")]
        for old_name, new_name in zip(tab_names, new_tab_names):
            if old_name != new_name:
                tabs.rename(old_name, new_name)
        tab_names[:] = new_tab_names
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
            return
        profile = profiles[variant.current()]
        nodes = profile.get("screenNodes") or ()
        ranks = steps(profile, "skillTree")
        targets = ranks[skill.current()].get("data") if skill.current() >= 0 else None
        skill_targets = targets if highlight.get() and nodes and isinstance(targets, dict) else {}
        boards, board_plan = [], ()
        if highlight_paragon.get() and paragon.current() >= 0:
            board_data = steps(profile, "paragon")[paragon.current()].get("data")
            if isinstance(board_data, list):
                boards = [b["screenBoard"] for b in board_data if isinstance(b, dict) and "screenBoard" in b]
                board_plan = format_paragon_plan(board_data, english=english)
        select_highlight((nodes, skill_targets, boards, board_plan) if skill_targets or boards or board_plan else None)

        entries, duplicates = gear_audit(profile, items)
        keys, nids, names = build_aspect_targets(profile, items)
        slot_zh, slot_en, unique_names = build_gear_targets(profile, items)
        dup_names = []
        remaining_names = []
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
                is_unlocked = bool(aspect_key and aspect_key in unlocked_aspects)
                if entry["duplicate"]:
                    status_lbl = tr("⚠ 威能重复", "⚠ Duplicate")
                    tag = ("duplicate",)
                    if disp_name not in dup_names:
                        dup_names.append(disp_name)
                elif is_unlocked:
                    status_lbl = tr("✓ 已解锁", "✓ Unlocked")
                    tag = ("unlocked",)
                else:
                    status_lbl = tr("未解锁", "Locked")
                    tag = ()
                    if disp_name and disp_name not in remaining_names:
                        remaining_names.append(disp_name)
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
            conflict_label.configure(text_color=COLORS["danger"])
        elif entries:
            conflict_var.set(tr("✓ 构筑威能无重复冲突", "✓ No duplicate aspect conflicts"))
            conflict_label.configure(text_color=COLORS["success"])
        else:
            conflict_var.set(tr("该构筑未包含装备威能条目", "No aspect gear slots in this build"))
            conflict_label.configure(text_color=COLORS["muted"])

        if on_build_aspects is not None:
            on_build_aspects({
                "keys": keys,
                "nids": nids,
                "names": names,
                "slot_affixes_zh": slot_zh,
                "slot_affixes_en": slot_en,
                "uniques": unique_names,
                "unlocked": set(unlocked_aspects),
                "duplicates": tuple(dup_names),
                "remaining": tuple(remaining_names),
                "sidebar_panel_zh": build_sidebar_panel_data(profile, items, english=False),
                "sidebar_panel_en": build_sidebar_panel_data(profile, items, english=True),
            })
        refresh_gear_controls()

        lines = [tr("技能栏", "Skill bar")]
        for name in profile.get("skillBar") or ():
            if isinstance(name, str) and name:
                lines.append(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.split("_", 1)[-1]))
        for field, label in (("specialization", tr("专精", "Specialization")),
                             ("talismans", tr("护身符", "Talismans"))):
            values = [str(value) for value in profile.get(field) or () if value]
            if values:
                lines.extend(("", label, *values))
        for combo, field, label in ((skill, "skillTree", tr("技能节点 ID / 点数", "Skill node IDs / ranks")),
                                    (paragon, "paragon", tr("巅峰盘 / 节点 ID", "Paragon boards / node IDs"))):
            if combo.current() < 0:
                continue
            data = steps(profile, field)[combo.current()].get("data")
            lines.extend(("", label))
            if field == "skillTree" and isinstance(data, dict):
                lines.append(", ".join(f"{node} × {rank}" for node, rank in data.items() if rank))
            elif field == "paragon" and isinstance(data, list):
                plan_lines = format_paragon_plan(data, english=english)
                if plan_lines:
                    lines.extend(plan_lines)
                for board in data:
                    if isinstance(board, dict):
                        nodes = board.get("nodes") or {}
                        lines.extend((str(board.get("id", "")), ", ".join(str(n) for n in nodes)))
        lines.extend(("", tr("关注的威能与暗金", "Tracked aspects and unique items")))
        for slot, name, base, power in gear_targets(profile, items):
            lines.append(f"{slot} · {name} · {base}" + (f" · #{power}" if power else ""))
        output.configure(state="normal")
        output.delete("1.0", "end")
        output.insert("1.0", "\n".join(lines))
        output.configure(state="disabled")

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

    def refresh_language(*_):
        for widget, zh, en in localized:
            text = tr(zh, en)
            widget.configure(text=text)
            fit_widget(widget, text, min_width=96, pad=36)
        if not profiles and pending_callback is None:
            title.set(tr("粘贴构筑链接后点击导入", "Paste a planner link, then import"))
        render()

    trace = language.trace_add("write", refresh_language)

    def start():
        nonlocal pending_callback
        selected = link.get().strip()
        url = history_choices().get(selected, selected)
        set_enabled(button, False)
        from planner_import import BrowserImportError, browser_build_host
        if browser_build_host(url):
            title.set(tr(
                "请在弹出的窗口完成验证，看到构筑后点击「读取构筑」。",
                "Complete the check in the popup, then choose Read build.",
            ))
        else:
            title.set(tr("正在导入…", "Importing…"))
        future = executor.submit(fetch_build, url)

        def finish():
            nonlocal profiles, items, pending_callback, active_url
            if not future.done():
                pending_callback = frame.after(80, finish)
                return
            pending_callback = None
            set_enabled(button, True)
            try:
                name, profiles, items = future.result()
            except BrowserImportError as exc:
                title.set(tr(exc.zh, exc.en))
                return
            except (OSError, ValueError, KeyError, TypeError):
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
        pending_callback = frame.after_idle(start)
    return frame
