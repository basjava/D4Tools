"""Notebook tab that switches war-plan trees and draws allocated nodes."""
from __future__ import annotations

import base64
import tkinter as tk
from tkinter import ttk

from warplan import (
    CANVAS_BG,
    DETAIL_WRAP,
    JOINT_RADIUS,
    LINE_ACTIVE,
    LINE_IDLE,
    NODE_ACTIVE,
    NODE_ACTIVE_TEXT,
    NODE_IDLE,
    NODE_IDLE_TEXT,
    NODE_RADIUS,
    SELECT_OUTLINE,
    SWITCH_ACTIVE_BG,
    SWITCH_ACTIVE_FG,
    SWITCH_FG,
    SWITCH_IDLE_BG,
    TREE_SHORT_EN,
    TREE_SHORT_ZH,
    clean_warplan_desc,
    layout_warplan_nodes,
    tree_spent_points,
)
from planner_hover import CappedDetailPane, CanvasNodeTip
from warplan_icons import warplan_icon_png

CANVAS_MIN_HEIGHT = 280
DETAIL_BG = "#f7f4ea"
MESSAGE_FILL = "#c8c8c8"
PROGRESS_IDLE_FG = "#c8c8c8"
HIT_SLOP = 2
LINE_WIDTH = 2
NODE_OUTLINE_WIDTH = 2
MESSAGE_SIDE_PAD = 24
MESSAGE_MIN_WIDTH = 40
SWITCH_ICON_SIZE = 22
NODE_ICON_SIZE = 24
JOINT_ICON_SIZE = 16
RANK_OFFSET = 8
RANK_FONT_SIZE = 8


class WarplanPanel:
    """Notebook tab that switches war-plan trees and draws allocated nodes."""

    def __init__(self, tabs, *, dpi_scale, tr):
        self.tr = tr
        self.dpi_scale = dpi_scale
        self.english = False
        self.profile = None
        self.inherited_from = None
        self.tree_index = 0
        self.selected_node = None
        self.frame = ttk.Frame(tabs, padding=6)
        tabs.add(self.frame, text=tr("战争计划", "War Plans"))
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
        self.switch_buttons = []
        self.canvas.bind("<Configure>", lambda _event: self.redraw())
        self.canvas.bind("<Button-1>", self._on_click)
        self._node_hits = []
        self._icon_photos = {}
        self.hover_tip = CanvasNodeTip(
            self.canvas, lambda: self._node_hits, self._hover_text,
            wraplength=round(DETAIL_WRAP * dpi_scale),
        )

    def set_tab_text(self, tabs):
        tabs.tab(self.frame, text=self.tr("战争计划", "War Plans"))

    def render(self, profile, *, english, imported, inherited_from=None):
        self.english = bool(english)
        self.profile = profile if imported else None
        self.inherited_from = inherited_from if imported else None
        self.selected_node = None
        self.hover_tip.hide()
        catalog = (profile or {}).get("warplanCatalog") or ()
        if catalog and self.tree_index >= len(catalog):
            self.tree_index = 0
        self._rebuild_switcher()
        self.redraw()

    def _icon_photo(self, icon_id, size, *, dim=False):
        if not icon_id:
            return None
        key = (int(icon_id), int(size), bool(dim))
        cached = self._icon_photos.get(key)
        if cached is not None:
            return cached
        png = warplan_icon_png(icon_id, size, dim=dim)
        if not png:
            return None
        photo = tk.PhotoImage(data=base64.b64encode(png))
        self._icon_photos[key] = photo
        return photo

    def _rebuild_switcher(self):
        for child in self.switcher.winfo_children():
            child.destroy()
        self.switch_buttons = []
        catalog = ((self.profile or {}).get("warplanCatalog") or ())
        warplan = ((self.profile or {}).get("warplan") or {})
        if not catalog:
            return
        icon_size = max(round(SWITCH_ICON_SIZE * self.dpi_scale), SWITCH_ICON_SIZE)
        for index, tree in enumerate(catalog):
            spent = tree_spent_points(warplan.get(tree["key"]))
            cap = tree.get("maxPoints") or 0
            short = (TREE_SHORT_EN if self.english else TREE_SHORT_ZH).get(tree["key"])
            title = short or (tree["name_en"] if self.english else tree["name_zh"])
            cell = tk.Frame(self.switcher, background=CANVAS_BG)
            cell.grid(row=0, column=index, padx=2, pady=4, sticky="n")
            active = index == self.tree_index
            photo = self._icon_photo(tree.get("icon"), icon_size, dim=not active)
            btn = tk.Button(
                cell, text=title, relief="flat", bd=0, padx=4, pady=2,
                background=SWITCH_ACTIVE_BG if active else SWITCH_IDLE_BG,
                foreground=SWITCH_ACTIVE_FG if active else SWITCH_FG,
                activebackground=SWITCH_ACTIVE_BG, activeforeground=SWITCH_ACTIVE_FG,
                command=lambda i=index: self._select_tree(i),
            )
            if photo is not None:
                btn.configure(image=photo, compound="top")
            btn.pack()
            tk.Label(
                cell, text=f"{spent}/{cap}", background=CANVAS_BG,
                foreground=SWITCH_ACTIVE_FG if active else PROGRESS_IDLE_FG,
            ).pack()
            self.switch_buttons.append(btn)
        for index in range(len(catalog)):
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
            self._draw_message(self.tr("导入构筑后在此查看战争计划。", "Import a build to see war plans."))
            return
        catalog = self.profile.get("warplanCatalog") or ()
        warplan = self.profile.get("warplan") or {}
        if not catalog:
            if warplan:
                self._draw_message(self.tr("战争计划图鉴加载失败。", "War plan catalog failed to load."))
            else:
                self._draw_message(self.tr("该构筑没有战争计划。", "This build has no war plan."))
            return
        if not warplan:
            self._draw_message(self.tr("当前变体没有战争计划加点。", "This variant has no war plan points."))
            return
        tree = catalog[self.tree_index]
        allocated = warplan.get(tree["key"]) or {}
        placed = layout_warplan_nodes(tree["nodes"], width, height)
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
        nodes = tree["nodes"]
        for start, end in tree["connections"]:
            if start not in placed or end not in placed:
                continue
            active = nodes[start]["id"] in allocated and nodes[end]["id"] in allocated
            self.canvas.create_line(
                *placed[start], *placed[end],
                fill=LINE_ACTIVE if active else LINE_IDLE, width=LINE_WIDTH,
            )

    def _node_icon_id(self, tree, node):
        if node.get("icon"):
            return node["icon"]
        if node["type"] in {"root", "joint"}:
            return tree.get("rootIcon")
        return None

    def _draw_nodes(self, tree, allocated, placed):
        radius = max(round(NODE_RADIUS * self.dpi_scale), NODE_RADIUS)
        joint = max(round(JOINT_RADIUS * self.dpi_scale), JOINT_RADIUS)
        icon_size = max(round(NODE_ICON_SIZE * self.dpi_scale), NODE_ICON_SIZE)
        joint_icon = max(round(JOINT_ICON_SIZE * self.dpi_scale), JOINT_ICON_SIZE)
        for index, node in enumerate(tree["nodes"]):
            if index not in placed:
                continue
            x, y = placed[index]
            rank = allocated.get(node["id"], 0)
            unnamed = node["type"] in {"root", "joint"} or not (node["name_zh"] or node["name_en"])
            size = joint if unnamed else radius
            photo = self._icon_photo(
                self._node_icon_id(tree, node),
                joint_icon if unnamed else icon_size,
                dim=not rank,
            )
            if photo is not None:
                size = max(size, (joint_icon if unnamed else icon_size) // 2)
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
            if rank and not unnamed:
                self.canvas.create_text(
                    x + RANK_OFFSET, y + RANK_OFFSET, text=str(rank),
                    fill=NODE_ACTIVE_TEXT if photo is None else NODE_ACTIVE,
                    font=("TkDefaultFont", RANK_FONT_SIZE, "bold"),
                )
            self._node_hits.append((node["id"], x, y, size + HIT_SLOP))

    def _inherited_note(self):
        if not self.inherited_from:
            return ""
        if self.english:
            return f"Current variant has no war plan; kept {self.inherited_from}."
        return f"当前变体没有战争计划，沿用「{self.inherited_from}」。"

    def _node_detail_text(self, node, allocated, *, hover=False):
        rank = allocated.get(node["id"], 0)
        title = node["name_en"] if self.english else node["name_zh"]
        desc = clean_warplan_desc(
            node["desc_en"] if self.english else node["desc_zh"],
            english=self.english,
            rank=rank or None,
            desc_by_rank=node["desc_by_rank_en"] if self.english else node["desc_by_rank_zh"],
        )
        unnamed = node["type"] in {"root", "joint"} or not title
        if hover and unnamed and not desc:
            return ""
        rank_text = f"  {rank}/{node.get('ranks') or 1}" if title else ""
        text = (title or node["id"]) + rank_text + (("\n" + desc) if desc else "")
        note = self._inherited_note()
        if note and not hover:
            text = f"{text}\n{note}"
        return text

    def _hover_text(self, node_id):
        catalog = ((self.profile or {}).get("warplanCatalog") or ())
        warplan = ((self.profile or {}).get("warplan") or {})
        if not catalog or self.tree_index >= len(catalog):
            return ""
        tree = catalog[self.tree_index]
        node = next((item for item in tree["nodes"] if item["id"] == node_id), None)
        if node is None:
            return ""
        return self._node_detail_text(node, warplan.get(tree["key"]) or {}, hover=True)

    def _update_detail(self, tree, allocated):
        if not self.selected_node:
            name = tree["name_en"] if self.english else tree["name_zh"]
            spent = tree_spent_points(allocated)
            text = f"{name}  {spent}/{tree.get('maxPoints') or 0}"
            note = self._inherited_note()
            if note:
                text = f"{text}\n{note}"
            self.detail.set(text)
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
