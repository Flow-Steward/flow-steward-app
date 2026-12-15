import type { ReactNode, RefObject } from "react";
import { useLayoutEffect, useRef } from "react";
import { createPortal } from "react-dom";

/**
 * A tooltip on the viewport layer (a portal to `body`), below its anchor or above
 * it when there is no room, kept inside the viewport and hidden while the anchor
 * is scrolled out of view. Render it only while it is shown; the anchor names it
 * with `aria-describedby={id}`.
 */
export function ViewportTooltip({
  anchor,
  children,
  id,
}: Readonly<{
  anchor: RefObject<HTMLElement | null>;
  children: ReactNode;
  id: string;
}>) {
  const tooltipRef = useRef<HTMLSpanElement>(null);

  useLayoutEffect(() => {
    const target = anchor.current;
    const tooltip = tooltipRef.current;
    if (!target || !tooltip) return;
    const position = () => {
      const box = target.getBoundingClientRect();
      const { width, height } = tooltip.getBoundingClientRect();
      const gap = Number.parseFloat(getComputedStyle(target).getPropertyValue("--fs-tooltip-offset")) || 8;
      const inset = 8;
      const { clientWidth, clientHeight } = document.documentElement;
      const below = box.bottom + gap;
      const top = below + height <= clientHeight - inset ? below : box.top - height - gap;
      const left = box.left + (box.width - width) / 2;
      tooltip.style.top = `${Math.max(inset, top)}px`;
      tooltip.style.left = `${Math.max(inset, Math.min(left, clientWidth - width - inset))}px`;
      tooltip.style.visibility = box.bottom < 0 || box.top > clientHeight ? "hidden" : "";
    };
    position();
    window.addEventListener("scroll", position, true);
    window.addEventListener("resize", position);
    return () => {
      window.removeEventListener("scroll", position, true);
      window.removeEventListener("resize", position);
    };
  }, [anchor, children]);

  return createPortal(
    <span className="fs-shell-tooltip fs-icon-button-viewport-tooltip" id={id} ref={tooltipRef} role="tooltip">
      {children}
    </span>,
    document.body,
  );
}
