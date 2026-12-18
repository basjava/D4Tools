"""Searchable, offline rune reference window."""
import json
import logging
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from res_scale import ui_dpi_scale
from runes import INVOCATION, RITUAL, SOURCE

LABELS = {
    "简体中文": {
        "title": "符文图鉴", "search": "搜索", "all": "全部",
        "ritual": "仪式", "invocation": "祈告", "name": "符文",
        "type": "类型", "rarity": "品质", "offering": "供品",
        "unique": "独特", "legendary": "传奇", "rare": "稀有", "magic": "魔法",
        "gain": "生成 {} 供品", "cost": "消耗 {} 供品",
        "cooldown": "冷却 {} 秒", "overflow": "溢出：{}", "empty": "找不到匹配的符文。",
        "watched": "只看关注", "watch": "关注选中符文", "unwatch": "取消关注",
        "save_error": "无法保存符文关注列表。",
        "count": "显示 {} / {} 条 · 3.3.0", "source": "资料来源",
    },
    "English": {
        "title": "Rune reference", "search": "Search", "all": "All",
        "ritual": "Ritual", "invocation": "Invocation", "name": "Rune",
        "type": "Type", "rarity": "Rarity", "offering": "Offering",
        "unique": "Unique", "legendary": "Legendary", "rare": "Rare", "magic": "Magic",
        "gain": "+{} Offering", "cost": "{} Offering required",
        "cooldown": "{} s cooldown", "overflow": "Overflow: {}", "empty": "No matching runes.",
        "watched": "Watched only", "watch": "Watch selected rune", "unwatch": "Unwatch",
        "save_error": "Could not save watched runes.",
        "count": "{} / {} entries · 3.3.0", "source": "Data source",
    },
}


def open_rune_window(root, language, watch_path):
    try:
        saved = json.loads(watch_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        saved = []
    except (OSError, ValueError):
        logging.exception("Could not read watched runes")
        saved = []
    watched = {key for key in saved if isinstance(key, str)} if isinstance(saved, list) else set()
    window = tk.Toplevel(root)
    dpi_scale = ui_dpi_scale(window)
    width = min(round(690 * dpi_scale), max(1, window.winfo_screenwidth() - round(48 * dpi_scale)))
    height = min(round(560 * dpi_scale), max(1, window.winfo_screenheight() - round(96 * dpi_scale)))
    window.geometry(f"{width}x{height}")
    window.minsize(min(width, round(480 * dpi_scale)), min(height, round(410 * dpi_scale)))
    window.bind("<Escape>", lambda _event: window.destroy())
    body = ttk.Frame(window, padding=12)
    body.pack(fill="both", expand=True)
    controls = ttk.Frame(body)
    controls.pack(fill="x", pady=(0, 8))
    search_label = ttk.Label(controls)
    search_label.pack(side="left", padx=(0, 6))
    query = tk.StringVar(master=window)
    search = ttk.Entry(controls, textvariable=query)
    search.pack(side="left", fill="x", expand=True)
    kind_filter = ttk.Combobox(controls, width=12, state="readonly")
    kind_filter.pack(side="left", padx=(8, 0))
    watched_only = tk.BooleanVar(master=window)
    watch_filter = ttk.Checkbutton(controls, variable=watched_only)
    watch_filter.pack(side="left", padx=(8, 0))

    listing = ttk.Frame(body)
    listing.pack(fill="both", expand=True)
    columns = ("name", "type", "rarity", "offering")
    table = ttk.Treeview(listing, columns=columns, show="headings", selectmode="browse")
    for column, width in zip(columns, (90, 110, 95, 105)):
        table.column(column, width=round(width * dpi_scale), minwidth=round(65 * dpi_scale), anchor="center")
    scrollbar = ttk.Scrollbar(listing, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    table.pack(side="left", fill="both", expand=True)

    details = ttk.Frame(body, padding=(0, 12, 0, 8))
    details.pack(fill="x")
    heading = ttk.Label(details, font="TkHeadingFont")
    heading.pack(anchor="w")
    description = ttk.Label(details, justify="left", wraplength=450)
    description.pack(anchor="w", pady=(4, 0))
    details.bind("<Configure>", lambda event: description.configure(wraplength=event.width))
    footer = ttk.Frame(body)
    footer.pack(fill="x")
    count = ttk.Label(footer)
    count.pack(side="left")
    watch_button = ttk.Button(footer)
    watch_button.pack(side="right", padx=(6, 0))
    table.tag_configure("watched", foreground="#247338")
    source = ttk.Button(footer, command=lambda: webbrowser.open(SOURCE))
    source.pack(side="right")

    kinds = ("all", "ritual", "invocation")
    records = {f"ritual/{row[0]}": ("ritual", row) for row in RITUAL}
    records.update({f"invocation/{row[0]}": ("invocation", row) for row in INVOCATION})

    def show_details(_event=None):
        labels = LABELS[language.get()]
        selected = table.selection()
        is_watched = bool(selected and selected[0] in watched)
        watch_button.configure(
            text=labels["unwatch" if is_watched else "watch"],
            state="normal" if selected else "disabled",
        )
        if not selected:
            heading.configure(text="")
            description.configure(text=labels["empty"])
            return
        kind, row = records[selected[0]]
        name, rarity, offering, *info = row
        english = language.get() == "English"
        heading.configure(text=f"{name} · {labels[kind]} · {labels[rarity]}")
        if kind == "ritual":
            lines = [labels["gain"].format(offering), info[english]]
        else:
            cooldown, zh, en, overflow_zh, overflow_en = info
            stats = labels["cost"].format(offering)
            if cooldown is not None:
                stats += " · " + labels["cooldown"].format(cooldown)
            lines = [stats, en if english else zh]
            overflow = overflow_en if english else overflow_zh
            if overflow:
                lines.append(labels["overflow"].format(overflow))
        description.configure(text="\n".join(lines))

    def refresh(*_):
        labels = LABELS[language.get()]
        window.title(labels["title"])
        search_label.configure(text=labels["search"])
        source.configure(text=labels["source"])
        watch_filter.configure(text=labels["watched"])
        index = max(0, kind_filter.current())
        kind_filter.configure(values=[labels[kind] for kind in kinds])
        kind_filter.current(index)
        for column in columns:
            table.heading(column, text=labels[column])
        selected = table.selection()
        table.delete(*table.get_children())
        term = query.get().strip().casefold()
        for key, (kind, row) in records.items():
            name, rarity, offering, *info = row
            if index and kind != kinds[index]:
                continue
            if watched_only.get() and key not in watched:
                continue
            searchable = (name, labels[kind], labels[rarity], *info)
            if term and not any(term in value.casefold() for value in searchable if isinstance(value, str)):
                continue
            marked = key in watched
            table.insert(
                "", "end", iid=key,
                values=(f"✔ {name}" if marked else name, labels[kind], labels[rarity], offering),
                tags=("watched",) if marked else (),
            )
        visible = table.get_children()
        count.configure(text=labels["count"].format(len(visible), len(records)))
        if visible:
            current = selected[0] if selected and table.exists(selected[0]) else visible[0]
            table.selection_set(current)
            table.focus(current)
            table.see(current)
        show_details()

    def toggle_watch():
        selected = table.selection()
        if not selected:
            return
        updated = watched ^ {selected[0]}
        temporary = watch_path.with_suffix(".tmp")
        try:
            watch_path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(sorted(updated)), encoding="utf-8")
            temporary.replace(watch_path)
        except OSError:
            logging.exception("Could not save watched runes")
            messagebox.showerror(window.title(), LABELS[language.get()]["save_error"], parent=window)
            return
        watched.clear()
        watched.update(updated)
        refresh()

    watch_button.configure(command=toggle_watch)
    watch_filter.configure(command=refresh)
    table.bind("<<TreeviewSelect>>", show_details)
    kind_filter.bind("<<ComboboxSelected>>", refresh)
    query.trace_add("write", refresh)
    trace = language.trace_add("write", refresh)

    def remove_language_trace(event):
        if event.widget is window:
            language.trace_remove("write", trace)

    window.bind("<Destroy>", remove_language_trace)
    refresh()
    search.focus_set()
    return window
