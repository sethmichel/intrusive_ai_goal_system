import tkinter as tk
from tkinter import simpledialog, ttk

from Config import BLOCKED_CATEGORY
from Item_Categories import check_new_category_name, get_category_names, set_category
from Summary_Reader import UNCATEGORIZED, category_kind, category_totals, load_summary

from gui_common import COLOR_BLOCKED_BG, COLOR_OVERDUE, format_due, format_seconds

'''
The Monitoring Data screen: apps + websites for a date range, with category totals, search and
re-categorizing (monitoring_system/Summary_Reader.py, Item_Categories.py).
'''

CATEGORIES_PER_ROW = 2  # monitoring screen's category-totals panel
CATEGORIZE_HINT = ("Click an item's Type (or right-click it) to change its category. "
                   "Ctrl/Shift-click or Ctrl+A to pick several first.")
TYPE_COLUMN = "#2"  # the "kind" column, as Treeview.identify_column() names it
SHIFT_OR_CONTROL = 0x0001 | 0x0004  # event.state bits


class MonitoringScreen(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        self.heading = ttk.Label(self, text="Monitoring Data", style="Heading.TLabel")
        self.heading.pack(anchor="w", padx=16, pady=(12, 6))
        self.summary = ttk.Label(self, style="Muted.TLabel")
        self.summary.pack(anchor="w", padx=16, pady=(0, 8))

        # per-category totals, CATEGORIES_PER_ROW to a row; hidden when the range has no data
        self.category_panel = ttk.Frame(self)

        # filters the table as you type (case-insensitive, matches anywhere in the name). It only
        # filters the already-loaded entries, so it's cheap enough to rerun on every keystroke.
        # The query is kept when switching ranges.
        self.entries = []
        self.search_row = search_row = ttk.Frame(self)
        search_row.pack(fill="x", padx=16, pady=(0, 8))
        ttk.Label(search_row, text="Search:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._fill_table())
        search_entry = ttk.Entry(search_row, textvariable=self.search_var, width=32)
        search_entry.pack(side="left", padx=(8, 8))
        search_entry.bind("<Escape>", lambda e: self.search_var.set(""))
        ttk.Button(search_row, text="Clear", command=lambda: self.search_var.set("")).pack(side="left")
        self.match_label = ttk.Label(search_row, style="CategoryTime.TLabel")
        self.match_label.pack(side="left", padx=(16, 0))

        self.categorize_message = ttk.Label(self, text=CATEGORIZE_HINT, style="Muted.TLabel")
        self.categorize_message.pack(anchor="w", padx=16, pady=(0, 6))

        self.range = None        # (label, start, end) on screen, to reload after recategorizing
        self._row_entries = {}   # tree row id -> entry
        self.category_menu = tk.Menu(self, tearoff=False)
        self._menu_choice = tk.StringVar()  # ticks the selected rows' current category in the menu

        self.table = table = ttk.Frame(self)
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.tree = ttk.Treeview(table, columns=("name", "kind", "time"), show="headings")
        self.tree.heading("name", text="App / Website", anchor="w")
        self.tree.heading("kind", text="Type ▾", anchor="w")
        self.tree.heading("time", text="Time", anchor="e")
        self.tree.column("name", width=420, anchor="w")
        self.tree.column("kind", width=140, anchor="w", stretch=False)
        self.tree.column("time", width=120, anchor="e", stretch=False)
        self.tree.tag_configure("blocked", background=COLOR_BLOCKED_BG, foreground=COLOR_OVERDUE)
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<Button-3>", self._open_category_menu)
        self.tree.bind("<Control-a>", lambda e: self.tree.selection_set(self.tree.get_children()) or "break")

    def show_range(self, label, start, end):
        today = self.app.today
        self.range = (label, start, end)
        self._show_message(CATEGORIZE_HINT)
        if start == end:
            self.heading.configure(text=f"Monitoring Data: {format_due(start, today)}")
        else:
            self.heading.configure(text=f"Monitoring Data: {label} ({format_due(start, today)} – {format_due(end, today)})")

        entries, days_with_data = load_summary(start, end)
        self.entries = entries
        self._fill_table()

        self._show_category_totals(entries)
        if entries:
            total = sum(e["seconds"] for e in entries)
            day_word = "day" if len(days_with_data) == 1 else "days"
            self.summary.configure(text=f"Total {format_seconds(total)} across {len(days_with_data)} {day_word} "
                                        f"with data. Today isn't included until it's summarized after midnight.")
        else:
            self.summary.configure(text="No summarized data for this range. Days get summarized after they end "
                                        "(at midnight, or the next time the tracker starts).")

    def _fill_table(self):
        """Show self.entries in the table, narrowed to names containing the search text."""
        query = self.search_var.get().strip().lower()
        shown = [e for e in self.entries if query in e["name"].lower()] if query else self.entries

        self.tree.delete(*self.tree.get_children())
        self._row_entries = {}
        for entry in shown:
            tags = ("blocked",) if entry["kind"] == BLOCKED_CATEGORY else ()
            row = self.tree.insert("", "end", values=(entry["name"], entry["kind"], format_seconds(entry["seconds"])),
                                   tags=tags)
            self._row_entries[row] = entry
        self.tree.yview_moveto(0)

        if not query:
            self.match_label.configure(text="")
        elif shown:
            match_word = "match" if len(shown) == 1 else "matches"
            self.match_label.configure(
                text=f"{len(shown)} {match_word} · {format_seconds(sum(e['seconds'] for e in shown))}")
        else:
            self.match_label.configure(text="No matches")

    def _show_message(self, text, error=False):
        self.categorize_message.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")

    def _on_click(self, event):
        """A plain click on a Type cell opens the category menu; anything else (and Shift/Ctrl-clicks,
        which build up a multi-row selection) falls through to the Treeview's normal selecting."""
        if (self.tree.identify_region(event.x, event.y) != "cell"
                or self.tree.identify_column(event.x) != TYPE_COLUMN
                or event.state & SHIFT_OR_CONTROL):
            return None
        return self._open_category_menu(event)

    def _open_category_menu(self, event):
        """Pop up the category choices for the clicked row -- or for every selected row, if the
        clicked one is part of a multi-row selection."""
        row = self.tree.identify_row(event.y)
        if not row:
            return None
        self.tree.focus_set()
        if row not in self.tree.selection():
            self.tree.selection_set(row)
        self.tree.focus(row)

        selected = [self._row_entries[r] for r in self.tree.selection() if r in self._row_entries]
        targets = [e for e in selected if e["kind"] != BLOCKED_CATEGORY]
        if not targets:
            self._show_message("Blocked content can't be recategorized here; it's set in the blocked-content "
                               "file outside the repo.", error=True)
            return "break"

        categories = get_category_names()
        kinds = {e["kind"] for e in targets}
        current = next((c for c in categories if kinds == {category_kind(c)}), "")
        if kinds <= {"App", "Website"}:
            current = UNCATEGORIZED
        self._menu_choice.set(current)

        menu = self.category_menu
        menu.delete(0, "end")
        item_word = "item" if len(targets) == 1 else "items"
        menu.add_command(label=f"Category for {len(targets)} {item_word}:", state="disabled")
        for category in categories + [UNCATEGORIZED]:
            if category == UNCATEGORIZED:
                menu.add_separator()
            menu.add_radiobutton(label=category, value=category, variable=self._menu_choice,
                                 command=lambda c=category: self._apply_category(targets, c))
        menu.add_command(label="New category…", command=lambda: self._new_category(targets))
        menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def _new_category(self, targets):
        name = simpledialog.askstring("New category", "Name for the new category:", parent=self)
        if name is None:
            return
        try:
            name = check_new_category_name(name)
        except ValueError as e:
            self._show_message(str(e), error=True)
            return
        # typing an existing category's name (in any case) just uses that one
        existing = {c.lower(): c for c in get_category_names()}
        self._apply_category(targets, existing.get(name.lower(), name))

    def _apply_category(self, targets, category):
        """Write targets' raw names into `category` (UNCATEGORIZED removes them from every
        category), then reload the table where it was scrolled to."""
        if category == UNCATEGORIZED:
            targets = [e for e in targets if e["kind"] not in ("App", "Website")]
        else:
            targets = [e for e in targets if e["kind"] != category_kind(category)]
        if not targets:
            self._show_message(f"Already in {category}.")
            return

        raw_names = [name for e in targets for name in e["raw_names"]]
        _, skipped_blocked = set_category(raw_names, None if category == UNCATEGORIZED else category)

        scrolled_to = self.tree.yview()[0]
        self.show_range(*self.range)
        self.tree.yview_moveto(scrolled_to)

        moved = len(raw_names) - skipped_blocked
        item_word = "item" if moved == 1 else "items"
        message = f"Moved {moved} {item_word} to {category} (saved to Categorizing_Items.json)."
        if skipped_blocked:
            message += f" Skipped {skipped_blocked} that match blocked content."
        self._show_message(message)

    def _show_category_totals(self, entries):
        for child in self.category_panel.winfo_children():
            child.destroy()
        if not entries:
            self.category_panel.pack_forget()
            return
        for i, (category, seconds) in enumerate(category_totals(entries)):
            row, pair = divmod(i, CATEGORIES_PER_ROW)
            if category == BLOCKED_CATEGORY:
                name_style, time_style = "CategoryBlocked.TLabel", "CategoryBlockedTime.TLabel"
            else:
                name_style, time_style = "TLabel", "CategoryTime.TLabel"
            ttk.Label(self.category_panel, text=f"{category}:", style=name_style).grid(
                row=row, column=pair * 2, sticky="w", padx=(0 if pair == 0 else 32, 8), pady=1)
            ttk.Label(self.category_panel, text=format_seconds(seconds), style=time_style).grid(
                row=row, column=pair * 2 + 1, sticky="w", pady=1)
        self.category_panel.pack(anchor="w", padx=16, pady=(0, 10), before=self.search_row)
