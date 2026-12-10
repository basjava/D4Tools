"""Embedded build reference panel with background planner imports."""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import re
import tkinter as tk
from tkinter import ttk

from builds import fetch_build, gear_targets, steps


def show_full_link_on_hover(link):
    popup = None
    timer = None

    def hide(_event=None):
        nonlocal popup, timer
        if timer is not None:
            link.after_cancel(timer)
            timer = None
        if popup is not None:
            popup.destroy()
            popup = None

    def show():
        nonlocal popup, timer
        timer = None
        value = link.get()
        if not value.strip():
            return
        popup = tk.Toplevel(link)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        tk.Label(popup, text=value, justify="left", padx=8, pady=5, relief="solid",
                 borderwidth=1, wraplength=min(680, link.winfo_screenwidth() - 32),
                 background="#fff8dc", foreground="#202020").pack()
        popup.update_idletasks()
        width, height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        x = min(link.winfo_rootx(), link.winfo_screenwidth() - width - 8)
        y = link.winfo_rooty() + link.winfo_height() + 5
        if y + height > link.winfo_screenheight():
            y = link.winfo_rooty() - height - 5
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        popup.deiconify()

    def schedule(_event):
        nonlocal timer
        hide()
        timer = link.after(350, show)

    link.bind("<Enter>", schedule, add="+")
    for event in ("<Leave>", "<ButtonPress>", "<KeyPress>", "<Unmap>", "<Destroy>"):
        link.bind(event, hide, add="+")


def create_build_panel(root, language, select_highlight, history_path):
    def tr(zh, en):
        return en if language.get() == "English" else zh

    frame = ttk.Frame(root, padding=12, relief="groove")
    localized = []

    def label(widget, zh, en):
        localized.append((widget, zh, en))
        widget.configure(text=tr(zh, en))
        return widget

    frame.columnconfigure(1, weight=1)
    frame.rowconfigure(5, weight=1)
    ttk.Label(frame, text="D2Core / Maxroll").grid(row=0, column=0, sticky="w")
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
    button = label(ttk.Button(frame, command=lambda: start()), "导入", "Import")
    button.grid(row=0, column=2)
    title = tk.StringVar(value=tr("粘贴暗黑核或 Maxroll 构筑链接", "Paste a D2Core or Maxroll planner link"))
    ttk.Label(frame, textvariable=title, width=1, anchor="w").grid(
        row=1, column=0, columnspan=2, sticky="ew", pady=8
    )
    options = ttk.Frame(frame)
    options.grid(row=1, column=2, rowspan=3, sticky="nw", padx=(4, 0))
    pinned = tk.BooleanVar(value=False)
    label(ttk.Checkbutton(options, variable=pinned,
                          command=lambda: root.attributes("-topmost", pinned.get())),
          "置顶", "Keep on top").pack(anchor="w")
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
    output = tk.Text(frame, width=52, height=20, wrap="word", state="disabled")
    output.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
    scroll = ttk.Scrollbar(frame, command=output.yview)
    scroll.grid(row=5, column=2, sticky="ns")
    output.configure(yscrollcommand=scroll.set)
    executor = ThreadPoolExecutor(max_workers=1)
    profiles, items = [], {}

    def render():
        if variant.current() < 0:
            return
        profile = profiles[variant.current()]
        nodes = profile.get("screenNodes") or ()
        ranks = steps(profile, "skillTree")
        targets = ranks[skill.current()].get("data") if skill.current() >= 0 else None
        skill_targets = targets if highlight.get() and nodes and isinstance(targets, dict) else {}
        boards = []
        if highlight_paragon.get() and paragon.current() >= 0:
            board_data = steps(profile, "paragon")[paragon.current()].get("data")
            if isinstance(board_data, list):
                boards = [b["screenBoard"] for b in board_data if isinstance(b, dict) and "screenBoard" in b]
        select_highlight((nodes, skill_targets, boards) if skill_targets or boards else None)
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
            widget.configure(text=tr(zh, en))
        if not profiles and pending_callback is None:
            title.set(tr("粘贴暗黑核或 Maxroll 构筑链接", "Paste a D2Core or Maxroll planner link"))
        render()

    trace = language.trace_add("write", refresh_language)

    def start():
        nonlocal pending_callback
        selected = link.get().strip()
        url = history_choices().get(selected, selected)
        button.state(["disabled"])
        title.set(tr("正在导入…", "Importing…"))
        future = executor.submit(fetch_build, url)

        def finish():
            nonlocal profiles, items, pending_callback, active_url
            if not future.done():
                pending_callback = frame.after(80, finish)
                return
            pending_callback = None
            button.state(["!disabled"])
            try:
                name, profiles, items = future.result()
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
            variant.current(names.index(restored) if restored in names else 0)
            select_variant()

        pending_callback = frame.after(80, finish)

    def close(event):
        if event.widget is frame:
            if pending_callback is not None:
                frame.after_cancel(pending_callback)
            language.trace_remove("write", trace)
            select_highlight(None)
            executor.shutdown(wait=False, cancel_futures=True)

    frame.bind("<Destroy>", close)
    if last_url:
        pending_callback = frame.after_idle(start)
    return frame
