import { useEffect } from "react";

// Counted, so the page stays locked until the last open modal closes,
// whatever order they close in.
let locks = 0;

/** Stops the page behind a modal from scrolling while `active`. A native
 *  dialog needs this too: showModal() makes the page inert, not unscrollable. */
export function useScrollLock(active: boolean) {
  useEffect(() => {
    if (!active) return;
    const root = document.documentElement;
    if (locks++ === 0) {
      // Pad by the scrollbar's width (0 where scrollbars overlay the page) so
      // the content doesn't jump sideways when the scrollbar goes away.
      const scrollbar = window.innerWidth - root.clientWidth;
      root.style.overflow = "hidden";
      if (scrollbar > 0) root.style.paddingRight = `${scrollbar}px`;
    }
    return () => {
      if (--locks > 0) return;
      root.style.overflow = "";
      root.style.paddingRight = "";
    };
  }, [active]);
}
