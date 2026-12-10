---
title: Budget Master Workbook
layout: default
nav_order: 7
has_children: false
permalink: /budget/
---

# Budget Master Workbook

The annual budget lives in one Excel workbook, the **budget master**. This page
explains which parts of it are locked, what you can edit, and how to change a
locked cell when you need to.

---

## How the Workbook Is Organized

| Tabs | What they hold |
|------|----------------|
| **Department tabs** (`10-CORP`, `11-PRES`, `12-VPUAA`, `13-VPEXT`, `14-VPSTD`) | One tab per portfolio. Each budget line, by month. |
| **Consolidated** | The whole GSS budget. Every cell adds up the department tabs; nothing is typed here. |
| **Supporting tabs** (FT Staff, RRSP, CPP EI RRSP, WSA HSA, Retention Bonus, Honoraria, WL Supporting) | The calculations behind salaries, benefits, honoraria and Work Learn. Department lines link to them. |
| **Assumptions** | The fixed numbers the budget is built on (rents, rates, CPI), with their sources. |

### Columns on a department tab

| Column | What it is |
|--------|------------|
| B | Account code (blank on total rows, which have their label here instead) |
| C | Line name |
| D | **Annual Target**: the amount budgeted for the year |
| E–P | The twelve months, June to May |
| Q | **Annual Budget**: the sum of the twelve months. It should equal the Annual Target. |
| R, S | Last year's budget and last year's projected actuals, for comparison |
| T | Notes |

### Rows on a department tab

Budget lines are grouped into four blocks, each closed by a total row:
**Operating Income**, **Restricted Income**, **Operating Expenses** and
**Restricted Expenses**. Below them, **Total Consolidated Income** and
**Total Consolidated Expenses** add the operating and restricted totals, and the
three **Net Income** rows (operating, restricted, consolidated) subtract
expenses from income. Some tabs have extra workings tables below the net rows.

---

## What Is Locked and What You Can Edit

| Tab | Locked | You can edit |
|-----|--------|--------------|
| Department tabs | Account codes and line names (B–C); every total and net row; the Annual Budget column (Q) | On budget lines: Annual Target, the months, last year's columns and Notes, including the formulas in them |
| Consolidated | The whole tab | Nothing. Change the department tab instead |
| Supporting tabs, Assumptions | Nothing | Everything |

The locked cells are arithmetic: they add up other cells and never need a
number typed into them. When someone types over a total, the total stops
following the lines above it, and nothing warns you. Locking stops that from
happening by accident. The sheets have no password, so anyone can unlock them
on purpose (see below).

{: .note }
> Locking only protects the shape of the budget. A budget line can still hold
> the wrong number, and its formula can still be edited. Run the
> [Budget Check]({% link docs/tools/budget-check.md %}) after every revision.

---

## Changing a Locked Cell

1. Go to **Review → Unprotect Sheet**. There is no password.
2. Make the change.
3. Go to **Review → Protect Sheet** and tick **Select locked cells**,
   **Select unlocked cells**, **Format columns** and **Format rows**. Leave the
   password blank and click **OK**.

Do this one tab at a time. Excel can't protect several tabs at once.

### Adding a budget line

1. Unprotect the department tab.
2. Insert the new row **inside** its block, above the block's total row, so the
   total's range grows to include it. A row inserted just below the total is
   left out of it.
3. Type the account code and line name, and fill in the Annual Target and
   months. Copy the Annual Budget formula (`=SUM(E:P)` for that row) from the
   row above.
4. If the code is new to the budget, add the same row to **Consolidated** (copy
   a neighbouring row's formulas and change the code). Unprotect Consolidated
   first, and protect it again afterwards.
5. Protect both tabs again, and run the
   [Budget Check]({% link docs/tools/budget-check.md %}).

{: .important }
> Don't copy several separate total cells at once (for example with **Cmd**-click
> or **Ctrl**-click) and paste them. Excel pastes them as plain numbers in one
> block, over the cells in between. Copy one total cell, or one continuous
> range, at a time.

---

## Re-applying the Locks

Use this on a new or rebuilt department tab, or if the locks have been lost.
On Windows, use **Ctrl** where these steps say **Cmd**.

1. Unprotect the tab if it is protected.
2. Press **Cmd+A**, then **Cmd+1** → **Protection**, untick **Locked** and click
   **OK**. This unlocks the whole tab.
3. Select the cells to lock, holding **Cmd** to add to the selection:
   - columns **B** and **C**;
   - column **Q**;
   - every total and net row (click the row number).
4. Press **Cmd+1** → **Protection**, tick **Locked** and click **OK**.
5. Protect the sheet as in [Changing a Locked Cell](#changing-a-locked-cell).

For **Consolidated**, skip steps 2–4: every cell is locked already, so
protecting the sheet locks the whole tab.

---

## How It Is Checked

The [Budget Check]({% link docs/tools/budget-check.md %}) confirms that every
total and net row adds up exactly the lines above it, in every column, that
Consolidated equals the sum of the department tabs, and that these locks are
in place. See
[Totals and sheet protection]({% link docs/tools/budget-check.md %}#totals-and-sheet-protection).
