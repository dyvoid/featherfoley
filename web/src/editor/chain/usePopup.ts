import React, { useEffect, useLayoutEffect } from "react";
import { anchorMoved } from "../../components/anchorMoved";

interface PopupRefs {
  /** Holds the trigger and the popup: a press or focus inside it keeps the popup open. */
  wrap: React.RefObject<HTMLElement>;
  trigger: React.RefObject<HTMLElement>;
  popup: React.RefObject<HTMLElement>;
}

/**
 * Places an open popup by its trigger and closes it on a press outside. It is fixed to the
 * window, so no scrolling panel clips it: below the trigger where it fits, above it otherwise,
 * their right edges in line. It would drift from the trigger when a scroll moves that or the
 * window resizes, so both close it. `close` must be stable.
 */
export function usePopup(open: boolean, close: () => void, { wrap, trigger, popup }: PopupRefs) {
  useLayoutEffect(() => {
    const el = popup.current;
    if (!open || !el || !trigger.current) {
      return;
    }
    const t = trigger.current.getBoundingClientRect();
    const h = el.offsetHeight;
    const gap = 4;
    const below = t.bottom + gap + h <= window.innerHeight - gap;
    el.style.top = `${below ? t.bottom + gap : Math.max(gap, t.top - gap - h)}px`;
    el.style.right = `${Math.max(gap, document.documentElement.clientWidth - t.right)}px`;
  }, [open, trigger, popup]);

  useEffect(() => {
    if (!open || !trigger.current) {
      return;
    }
    const onPointerDown = (e: MouseEvent) => {
      if (!wrap.current?.contains(e.target as Node)) {
        close();
      }
    };
    const moved = anchorMoved(trigger.current);
    const onScroll = () => {
      if (moved()) {
        close();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", close);
    };
  }, [open, close, wrap, trigger]);
}

const menuItems = (menu: HTMLElement | null) =>
  Array.from(menu?.querySelectorAll<HTMLElement>("[role='menuitem']") ?? []);

/** Focuses an open menu's current item (`data-current`), or its first. */
export function focusMenu(menu: HTMLElement | null): void {
  const items = menuItems(menu);
  (items.find((el) => el.dataset.current === "true") ?? items[0])?.focus();
}

/** A menu's keys: arrows, Home and End move, Escape and Tab close it. */
export function menuKeyDown(
  e: React.KeyboardEvent,
  menu: HTMLElement | null,
  trigger: HTMLElement | null,
  close: () => void
): void {
  const items = menuItems(menu);
  const at = items.indexOf(document.activeElement as HTMLElement);
  if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation(); // an open menu owns Escape; keep it from the Studio
    close();
    trigger?.focus();
  } else if (e.key === "Tab") {
    // From the trigger, so the browser's Tab moves on from there.
    trigger?.focus();
    close();
  } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    e.stopPropagation();
    const step = e.key === "ArrowDown" ? 1 : -1;
    items[(at + step + items.length) % items.length]?.focus();
  } else if (e.key === "Home" || e.key === "End") {
    e.preventDefault();
    e.stopPropagation();
    items[e.key === "Home" ? 0 : items.length - 1]?.focus();
  }
}
