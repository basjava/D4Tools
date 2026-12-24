"""Notebook tab that switches hired mercenaries and draws their skill trees."""
from __future__ import annotations

import base64
import tkinter as tk
from tkinter import ttk

from mercenary import (
    MERCENARY_TAB_COUNT,
    PRIMARY_TAB,
    REINFORCEMENT_TAB,
    allocated_mercenary_skills,
    catalog_mercenary,
    layout_mercenary_nodes,
    SKILL_MAX_RANK,
    mercenary_core_desc,
    skill_display_desc,
)
from planner_hover import CappedDetailPane, CanvasNodeTip
from warplan_icons import mercenary_icon_png
from warplan import (
    CANVAS_BG,
    DETAIL_WRAP,
    JOINT_RADIUS,
    LINE_ACTIVE,
    LINE_IDLE,
    NODE_ACTIVE,
    NODE_IDLE,
    NODE_RADIUS,
    SELECT_OUTLINE,
    SWITCH_ACTIVE_BG,
    SWITCH_ACTIVE_FG,
    SWITCH_FG,
    SWITCH_IDLE_BG,
    clean_warplan_desc,
)

CANVAS_MIN_HEIGHT = 280
DETAIL_BG = "#f7f4ea"
MESSAGE_FILL = "#c8c8c8"
HIT_SLOP = 2
LINE_WIDTH = 2
NODE_OUTLINE_WIDTH = 2
MESSAGE_SIDE_PAD = 24
MESSAGE_MIN_WIDTH = 40
SWITCH_PAD_X = 8
SWITCH_PAD_Y = 4
NODE_ICON_SIZE = 24
JOINT_ICON_SIZE = 16


class MercenaryPanel:
    """Notebook tab that switches primary / reinforcement mercenaries and draws trees."""

    def __init__(self, tabs, *, dpi_scale, tr):
        self.tr = tr
        self.dpi_scale = dpi_scale
        self.english = False
        self.profile = None
        self.inherited_from = None
        self.tree_index = PRIMARY_TAB
        self.selected_node = None
        self.frame = ttk.Frame(tabs, padding=6)
        tabs.add(self.frame, text=tr("雇佣兵", "Mercenaries"))
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        self.switcher = tk.Frame(self.frame, background=CANVAS_BG)
        self.switcher.grid(row=0, column=0, sticky="ew")
        self.canvas = tk.Canvas(
            self.frame, background=CANVAS_BG, highlightthickness=0,
            height=round(CANVAS_MIN_HEIGHT * dpi_scale),
        )
        self.canvas.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.detail = CappedDetailPane(
            self.frame, wraplength=round(DETAIL_WRAP * dpi_scale), background=DETAIL_BG,
        )
        self.detail.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.canvas.bind("<Configure>", lambda _event: self.redraw())
        self.canvas.bind("<Button-1>", self._on_click)
        self._node_hits = []
        self._icon_photos = {}
        self.hover_tip = CanvasNodeTip(
            self.canvas, lambda: self._node_hits, self._hover_text,
            wraplength=round(DETAIL_WRAP * dpi_scale),
        )

    def set_tab_text(self, tabs):
        tabs.tab(self.frame, text=self.tr("雇佣兵", "Mercenaries"))

    def render(self, profile, *, english, imported, inherited_from=None):
        self.english = bool(english)
        self.profile = profile if imported else None
        self.inherited_from = inherited_from if imported else None
        self.selected_node = None
        self.hover_tip.hide()
        if self.tree_index >= MERCENARY_TAB_COUNT:
            self.tree_index = PRIMARY_TAB
        self._rebuild_switcher()
        self.redraw()

    def _loadout(self):
        return ((self.profile or {}).get("mercenary") or {})

    def _catalog(self):
        return ((self.profile or {}).get("mercenaryCatalog") or {})

    def _current_merc_key(self):
        loadout = self._loadout()
        if self.tree_index == REINFORCEMENT_TAB:
            return loadout.get("reinforcement") or ""
        return loadout.get("primary") or ""

    def _current_tree(self):
        return (self._catalog().get("trees") or {}).get(self._current_merc_key()) or {}

    def _merc_label(self, merc_key, role_zh, role_en):
        merc = catalog_mercenary(self._catalog(), merc_key)
        role = role_en if self.english else role_zh
        if not merc:
            return role
        name = merc["name_en"] if self.english else merc["name_zh"]
        return f"{role} {name}"

    def _rebuild_switcher(self):
        for child in self.switcher.winfo_children():
            child.destroy()
        loadout = self._loadout()
        if not loadout:
            return
        labels = (
            (PRIMARY_TAB, self._merc_label(loadout.get("primary"), "主战", "Hired")),
            (REINFORCEMENT_TAB, self._merc_label(loadout.get("reinforcement"), "援兵", "Reinforcement")),
        )
        for index, title in labels:
            active = index == self.tree_index
            btn = tk.Button(
                self.switcher, text=title, relief="flat", bd=0,
                padx=SWITCH_PAD_X, pady=SWITCH_PAD_Y,
                background=SWITCH_ACTIVE_BG if active else SWITCH_IDLE_BG,
                foreground=SWITCH_ACTIVE_FG if active else SWITCH_FG,
                activebackground=SWITCH_ACTIVE_BG, activeforeground=SWITCH_ACTIVE_FG,
                command=lambda i=index: self._select_tree(i),
            )
            btn.pack(side="left", padx=SWITCH_PAD_X, pady=SWITCH_PAD_Y)
            self.switcher.columnconfigure(index, weight=1)

    def _select_tree(self, index):
        self.tree_index = index
        self.selected_node = None
        self.hover_tip.hide()
        self._rebuild_switcher()
        self.redraw()

    def redraw(self):
        self.canvas.delete("all")
        self._node_hits = []
        width = max(self.canvas.winfo_width(), 1)
        height = max(self.canvas.winfo_height(), 1)
        if self.profile is None:
            self._draw_message(self.tr("导入构筑后在此查看雇佣兵。", "Import a build to see mercenaries."))
            return
        catalog = self._catalog()
        loadout = self._loadout()
        if not catalog.get("trees"):
            if loadout:
                self._draw_message(self.tr("雇佣兵图鉴加载失败。", "Mercenary catalog failed to load."))
            else:
                self._draw_message(self.tr("该构筑没有雇佣兵。", "This build has no mercenary."))
            return
        if not loadout:
            self._draw_message(self.tr("当前变体没有雇佣兵。", "This variant has no mercenary."))
            return
        tree = self._current_tree()
        if not tree.get("nodes"):
            self._draw_message(self.tr("当前雇佣兵没有技能树。", "This mercenary has no skill tree."))
            return
        allocated = allocated_mercenary_skills(loadout, catalog, self.tree_index)
        placed = layout_mercenary_nodes(tree["nodes"], width, height)
        self._draw_connections(tree, allocated, placed)
        self._draw_nodes(tree, allocated, placed)
        self._update_detail(tree, allocated)

    def _draw_message(self, text):
        self.detail.set("")
        width = max(self.canvas.winfo_width(), 1)
        height = max(self.canvas.winfo_height(), 1)
        self.canvas.create_text(
            width / 2, height / 2, text=text, fill=MESSAGE_FILL,
            width=max(width - MESSAGE_SIDE_PAD, MESSAGE_MIN_WIDTH),
        )

    def _draw_connections(self, tree, allocated, placed):
        nodes = {node["id"]: node for node in tree["nodes"]}
        for start, end in tree.get("connections") or ():
            if start not in placed or end not in placed:
                continue
            start_on = nodes[start]["key"] in allocated
            end_on = nodes[end]["key"] in allocated
            self.canvas.create_line(
                *placed[start], *placed[end],
                fill=LINE_ACTIVE if start_on and end_on else LINE_IDLE, width=LINE_WIDTH,
            )

    def _icon_photo(self, icon_id, size, *, dim=False):
        if not icon_id:
            return None
        key = (int(icon_id), int(size), bool(dim))
        cached = self._icon_photos.get(key)
        if cached is not None:
            return cached
        png = mercenary_icon_png(icon_id, size, dim=dim)
        if not png:
            return None
        photo = tk.PhotoImage(data=base64.b64encode(png))
        self._icon_photos[key] = photo
        return photo

    def _draw_nodes(self, tree, allocated, placed):
        radius = max(round(NODE_RADIUS * self.dpi_scale), NODE_RADIUS)
        joint = max(round(JOINT_RADIUS * self.dpi_scale), JOINT_RADIUS)
        icon_size = max(round(NODE_ICON_SIZE * self.dpi_scale), NODE_ICON_SIZE)
        joint_icon = max(round(JOINT_ICON_SIZE * self.dpi_scale), JOINT_ICON_SIZE)
        index_by_id = {node["id"]: index for index, node in enumerate(tree["nodes"])}
        for node in tree["nodes"]:
            index = index_by_id[node["id"]]
            if index not in placed:
                continue
            x, y = placed[index]
            rank = allocated.get(node["key"], 0)
            large = bool(node.get("large"))
            size = radius if large else joint + HIT_SLOP
            photo = self._icon_photo(
                node.get("icon"),
                icon_size if large else joint_icon,
                dim=not rank,
            )
            if photo is not None:
                size = max(size, (icon_size if large else joint_icon) // 2)
                self.canvas.create_image(x, y, image=photo)
                if self.selected_node == node["id"] or rank:
                    outline = SELECT_OUTLINE if self.selected_node == node["id"] else NODE_ACTIVE
                    self.canvas.create_oval(
                        x - size, y - size, x + size, y + size,
                        outline=outline, width=NODE_OUTLINE_WIDTH,
                    )
            else:
                fill = NODE_ACTIVE if rank else NODE_IDLE
                outline = SELECT_OUTLINE if self.selected_node == node["id"] else fill
                self.canvas.create_oval(
                    x - size, y - size, x + size, y + size,
                    fill=fill, outline=outline, width=NODE_OUTLINE_WIDTH,
                )
            self._node_hits.append((node["id"], x, y, size + HIT_SLOP))

    def _inherited_note(self):
        if not self.inherited_from:
            return ""
        if self.english:
            return f"Current variant has no mercenary; kept {self.inherited_from}."
        return f"当前变体没有雇佣兵，沿用「{self.inherited_from}」。"

    def _summary_text(self):
        loadout = self._loadout()
        catalog = self._catalog()
        merc = catalog_mercenary(catalog, self._current_merc_key()) or {}
        name = (merc.get("name_en") if self.english else merc.get("name_zh")) or self._current_merc_key()
        type_name = (merc.get("type_en") if self.english else merc.get("type_zh")) or ""
        lines = [f"{name}  {type_name}".strip()]
        if self.tree_index == REINFORCEMENT_TAB:
            skill = (catalog.get("skills") or {}).get(loadout.get("skill") or "") or {}
            skill_name = (skill.get("name_en") if self.english else skill.get("name_zh")) or loadout.get("skill") or ""
            opportunity = (catalog.get("opportunities") or {}).get(loadout.get("opportunity") or "") or {}
            opp_desc = clean_warplan_desc(
                opportunity.get("desc_en") if self.english else opportunity.get("desc_zh"),
                english=self.english,
            )
            if skill_name:
                lines.append(("Skill: " if self.english else "技能：") + skill_name)
            if opp_desc:
                lines.append(("Opportunity: " if self.english else "时机：") + opp_desc)
            skill_desc = skill_display_desc(skill, english=self.english)
            if skill_desc:
                lines.append(skill_desc)
        note = self._inherited_note()
        if note:
            lines.append(note)
        return "\n".join(lines)

    def _node_detail_text(self, node, allocated, *, hover=False):
        rank = allocated.get(node["key"], 0)
        title = node["name_en"] if self.english else node["name_zh"]
        desc = skill_display_desc(node, english=self.english)
        if hover:
            desc = mercenary_core_desc(desc)
        rank_text = f"  {rank}/{SKILL_MAX_RANK}" if title else ""
        text = (title or node["key"]) + rank_text + (("\n" + desc) if desc else "")
        note = self._inherited_note()
        if note and not hover:
            text = f"{text}\n{note}"
        return text

    def _hover_text(self, node_id):
        tree = self._current_tree()
        node = next((item for item in tree.get("nodes") or () if item["id"] == node_id), None)
        if node is None:
            return ""
        allocated = allocated_mercenary_skills(self._loadout(), self._catalog(), self.tree_index)
        return self._node_detail_text(node, allocated, hover=True)

    def _update_detail(self, tree, allocated):
        if not self.selected_node:
            self.detail.set(self._summary_text())
            return
        node = next((item for item in tree["nodes"] if item["id"] == self.selected_node), None)
        if node is None:
            self.detail.set("")
            return
        self.detail.set(self._node_detail_text(node, allocated))

    def _on_click(self, event):
        for node_id, x, y, radius in self._node_hits:
            if (event.x - x) ** 2 + (event.y - y) ** 2 <= radius ** 2:
                self.selected_node = node_id
                self.redraw()
                return
