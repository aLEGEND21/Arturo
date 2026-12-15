"use client";

import { useId, useLayoutEffect, useState } from "react";
import { applyTheme, onSystemThemeChange, resolveTheme, storedTheme, toggleTheme } from "@/lib/theme";
import { buttonClass } from "@/lib/ui";

/* Keeps <html data-theme> right after the inline script has done the first
   paint: it follows the system setting while nothing is saved, and re-applies
   the attribute in development, where Strict Mode's remount strips
   attributes React doesn't manage. Lives in the layout, not the nav, because
   the login page has no nav. */
export function ThemeSync() {
  useLayoutEffect(() => {
    applyTheme(resolveTheme());
    return onSystemThemeChange(() => {
      if (!storedTheme()) applyTheme(resolveTheme());
    });
  }, []);
  return null;
}

const morph = "origin-center transition-[transform,opacity] duration-300 ease-out motion-reduce:transition-none";

/* The nav's light/dark switch. At rest the icon is the current theme (sun in
   light, moon in dark); hovering morphs it into the other one, a preview of
   what a click does.

   The icon is driven by CSS alone, through `--moon` (0 = sun, 1 = moon), so
   it is right on first paint: React never needs to know the theme, which it
   couldn't during prerender. `dark:` sets the resting shape and `data-flip`
   inverts it. */
export function ThemeToggle() {
  const maskId = useId();
  const [hover, setHover] = useState(false);
  // After a click the theme has changed under the pointer. Without this the
  // hover preview would flip straight back to the icon just left behind, so
  // the preview stays off until the pointer leaves.
  const [settled, setSettled] = useState(false);

  return (
    <button
      type="button"
      className={buttonClass({
        variant: "secondary",
        // 29px is the height of the labeled nav buttons beside it.
        className:
          "size-[29px] p-0 [--moon:0] dark:[--moon:1] data-[flip]:[--moon:1] dark:data-[flip]:[--moon:0]",
      })}
      data-flip={hover && !settled ? "" : undefined}
      onPointerEnter={() => setHover(true)}
      onPointerLeave={() => {
        setHover(false);
        setSettled(false);
      }}
      onClick={() => {
        toggleTheme();
        setSettled(true);
      }}
      aria-label="Switch between light and dark mode"
      title="Switch between light and dark mode"
    >
      <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
        <mask id={maskId}>
          <rect width="24" height="24" fill="white" />
          {/* Slides in from the top right to bite the crescent out of the disc. */}
          <circle
            cx="17.5"
            cy="7.5"
            r="8"
            fill="black"
            className={morph}
            style={{
              transform: "translate(calc((1 - var(--moon)) * 12px), calc((1 - var(--moon)) * -12px))",
            }}
          />
        </mask>
        <g mask={`url(#${maskId})`}>
          <circle
            cx="12"
            cy="12"
            r="5"
            fill="currentColor"
            className={morph}
            style={{ transform: "scale(calc(1 + 0.8 * var(--moon)))" }}
          />
        </g>
        <g
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          className={morph}
          style={{
            opacity: "calc(1 - var(--moon))",
            transform: "rotate(calc(var(--moon) * -60deg)) scale(calc(1 - 0.5 * var(--moon)))",
          }}
        >
          <path d="M12 1.5v2.5M12 20v2.5M1.5 12H4M20 12h2.5M4.6 4.6l1.8 1.8M17.6 17.6l1.8 1.8M4.6 19.4l1.8-1.8M17.6 6.4l1.8-1.8" />
        </g>
      </svg>
    </button>
  );
}
