/* Layout recipe for task rows (today list and all-tasks list).

   Chips and the due date sit to the right of the title on wide screens and
   drop below it on phones. On phones the row is a two-line grid: the title
   block and the meta cluster stack in the text column, while the leading
   controls and the effort dot span both lines so they stay centered against
   the whole row. */
import { cn } from "@/lib/utils";

export const rowPadding = "py-row-y pr-row-r pl-row-l";

/** The space between a row's cells. Every kind of row (task, add, recurring,
 *  history) uses this one value, so the handles, checkboxes and titles of
 *  neighbouring rows sit in the same columns; it tightens on phones. The
 *  two-line phone grid in `taskRowClass` sets the same 8px as `gap-x-2`. */
export const rowGap = "gap-2.5 phone:gap-2";

/** Left inset on phones for rows that lead with the checkbox (All tasks,
 *  past days) and not the narrow drag handle: the phone inset of `pl-row-l`
 *  leaves the box tight against the frame. This matches the phone `rowGap`,
 *  so the checkbox has the same space on both sides. */
export const checkboxInset = "phone:pl-2";

/** The row itself. `cols` is its phone grid template. */
export function taskRowClass(cols: "backlog" | "today", className?: string) {
  return cn(
    "flex items-center gap-2.5 phone:grid phone:gap-x-2 phone:gap-y-0",
    cols === "today" ? "phone:grid-cols-[auto_auto_1fr_auto]" : "phone:grid-cols-[auto_1fr_auto]",
    rowPadding,
    cols === "backlog" && checkboxInset,
    className
  );
}

/** Recurring rows stay on one line at every width. The streak tag is taller
 *  than the title line, so a pixel less padding keeps the row height. */
export const recurringRowClass = cn(
  "flex items-center py-[calc(var(--spacing-row-y)_-_1px)] pr-row-r pl-row-l",
  rowGap
);

/** A past day's rows: read-only, checkbox first. */
export const historyRowClass = cn("flex items-center", rowGap, rowPadding, checkboxInset);

/** Margins for whatever stands in the drag handle's column (the handle, its
 *  spacer on done rows and in the today add row). The handle is a 14px
 *  target, but the dots drawn in it are under 6px wide, with 4px of empty
 *  slot on each side. Uncorrected, the checkbox looks further from the dots
 *  than from the title. Pulling the right edge in by that 4px makes the gap
 *  the eye sees equal to `rowGap`; phones also take 2px off the left, so the
 *  dots sit as far from the frame as from the checkbox. */
export const handleSlot = "-mr-1 phone:-ml-0.5";

/** A slot the width of the checkbox, for an icon that stands in the
 *  checkbox's column (the All tasks add row's plus), so the text after it
 *  starts where the titles do. */
export const checkboxSlot = "grid w-[18px] flex-none place-items-center";

/** Leading controls (handle, checkbox): span both lines on phones. */
export const spanBothLines = "phone:row-[1/span_2]";

/** The trailing effort dot: both lines, last column. */
export const trailingCell = "phone:row-[1/span_2] phone:col-[-2]";

/** Title block. Tighter leading on phones pulls the lines closer. */
export function rowTextClass(col: 2 | 3) {
  return cn(
    "min-w-0 flex-1 phone:row-start-1 phone:*:leading-[1.35]",
    col === 2 ? "phone:col-start-2" : "phone:col-start-3"
  );
}

/** Chips + due date. On phones a line holding a chip gets 3px back above
 *  it, so the chip's box doesn't crowd the text; a plain date sits as close
 *  as the description does to the title. */
export function rowMetaClass(col: 2 | 3, hasChip: boolean) {
  return cn(
    "inline-flex items-center gap-2.5 phone:row-start-2 phone:leading-[1.35]",
    col === 2 ? "phone:col-start-2" : "phone:col-start-3",
    hasChip && "phone:mt-[3px]"
  );
}

export const rowTitle = "truncate text-[14px]";
/** The notes under a title: one line, then an ellipsis. The full text is in
 *  the drawer. This is a clamp and not `truncate` because notes hold links,
 *  whose `break-all` can start a new line after each one even under nowrap.
 *  `break-all` here fills the line to its edge, as `truncate` would. */
export const rowSubline = "line-clamp-1 break-all text-[11.5px] text-muted";
