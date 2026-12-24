import { useCallback, useEffect, useRef, useState } from "react";
import { useRobot } from "../contexts/RobotContext";
export const directions = {
  w: [1, 0, 0],
  s: [-1, 0, 0],
  a: [0, 1, 0],
  d: [0, -1, 0],
  q: [0, 0, 1],
  e: [0, 0, -1],
} as const;
export type Direction = keyof typeof directions;
/** Where a direction is being held. Letting go of the mouse must not release a key, and vice versa. */
export type HoldSource = "pointer" | "button" | "keyboard";
/** By physical key, so a Vietnamese input method or another layout does not change the controls. */
function directionOf(event: KeyboardEvent): Direction | null {
  const key = (/^Key([A-Z])$/.exec(event.code)?.[1] ?? event.key).toLowerCase();
  return key in directions ? key as Direction : null;
}
export function useManualControl(speed: number) {
  const { owner, controlState, link, move, stopMove, requestStop, snapshot, canOperate } = useRobot();
  const [active, setActive] = useState<Direction | null>(null);
  const held = useRef<Direction | null>(null);
  const moveRef = useRef(move);
  moveRef.current = move;
  const enabled = canOperate && owner === "manual" && controlState === "active" &&
    (link === "CONNECTED" || link === "DEGRADED") &&
    snapshot?.status.controlVerified === true && snapshot.status.ownership === "manual";
  const stopRef = useRef(requestStop);
  stopRef.current = requestStop;
  const drivingRef = useRef(false);
  drivingRef.current = owner === "manual";
  const sendRef = useRef<(key: Direction) => void>(() => {});
  const repeatTimer = useRef<number | undefined>(undefined);
  /** Pending key releases. One timer per key: another key must never cancel a release. */
  const keyUpTimers = useRef(new Map<Direction, number>());
  const clearRepeat = useCallback(() => {
    if (repeatTimer.current !== undefined) {
      window.clearInterval(repeatTimer.current);
      repeatTimer.current = undefined;
    }
  }, []);
  const keepHeld = useCallback((key: Direction) => {
    window.clearTimeout(keyUpTimers.current.get(key));
    keyUpTimers.current.delete(key);
  }, []);
  /** Everything held right now, oldest first. The newest one drives. */
  const holds = useRef<{ key: Direction; source: HoldSource }[]>([]);
  const drive = useCallback((key: Direction | null) => {
    if (held.current === key) return;
    clearRepeat();
    held.current = key;
    setActive(key);
    if (key === null) { stopMove(); return; }
    sendRef.current(key);
    repeatTimer.current = window.setInterval(() => {
      if (held.current) sendRef.current(held.current);
    }, 45);
  }, [clearRepeat, stopMove]);
  const follow = useCallback(() => drive(holds.current.at(-1)?.key ?? null), [drive]);
  const release = useCallback((source: HoldSource, key?: Direction) => {
    holds.current = holds.current.filter(hold => hold.source !== source || (key !== undefined && hold.key !== key));
    follow();
  }, [follow]);
  const releaseAll = useCallback(() => {
    for (const timer of keyUpTimers.current.values()) window.clearTimeout(timer);
    keyUpTimers.current.clear();
    holds.current = [];
    follow();
  }, [follow]);
  const liveVx = snapshot?.control?.limits?.[0] ?? 0;
  const liveVy = snapshot?.control?.limits?.[1] ?? 0;
  const liveWz = snapshot?.control?.limits?.[2] ?? 0;
  const sendVelocity = useCallback(
    (key: Direction) => {
      if (!enabled) return;
      const [x, y, z] = directions[key];
      moveRef.current({
        vx: (x * liveVx * speed) / 100,
        vy: (y * liveVy * speed) / 100,
        wz: (z * liveWz * speed) / 100,
      });
    },
    [speed, liveVx, liveVy, liveWz, enabled],
  );
  sendRef.current = sendVelocity;
  const press = useCallback(
    (key: Direction, source: HoldSource) => {
      if (!enabled) return;
      holds.current = [...holds.current.filter(hold => hold.source !== source || hold.key !== key), { key, source }];
      follow();
    },
    [enabled, follow],
  );
  const pressRef = useRef(press);
  pressRef.current = press;
  useEffect(() => {
    const editable = (target: EventTarget | null) =>
      target instanceof HTMLElement &&
      ((target.tagName === "INPUT" && (target as HTMLInputElement).type !== "range") ||
        ["SELECT", "TEXTAREA"].includes(target.tagName) ||
        target.isContentEditable);
    const down = (event: KeyboardEvent) => {
      if (
        editable(event.target) ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey
      )
        return;
      if (event.key === " " && drivingRef.current) {
        // Before any focused button sees it: Space always means STOP while driving.
        event.preventDefault();
        event.stopPropagation();
        if (!event.repeat) void stopRef.current();
        return;
      }
      const key = directionOf(event);
      if (!key) return;
      event.preventDefault();
      keepHeld(key);
      if (!event.repeat) pressRef.current(key, "keyboard");
    };
    const up = (event: KeyboardEvent) => {
      const key = directionOf(event);
      if (!key || !holds.current.some(hold => hold.source === "keyboard" && hold.key === key)) return;
      // Some keyboards repeat as up/down pairs; a real release lasts longer than this.
      keepHeld(key);
      keyUpTimers.current.set(key, window.setTimeout(() => {
        keyUpTimers.current.delete(key);
        release("keyboard", key);
      }, 40));
    };
    const hidden = () => {
      if (document.hidden) releaseAll();
    };
    const pointerReleased = () => release("pointer");
    document.addEventListener("keydown", down, true);
    document.addEventListener("keyup", up);
    window.addEventListener("blur", releaseAll);
    // An open context menu swallows the key-up events.
    window.addEventListener("contextmenu", releaseAll);
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("pointerup", pointerReleased);
    window.addEventListener("pointercancel", pointerReleased);
    return () => {
      document.removeEventListener("keydown", down, true);
      document.removeEventListener("keyup", up);
      window.removeEventListener("blur", releaseAll);
      window.removeEventListener("contextmenu", releaseAll);
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("pointerup", pointerReleased);
      window.removeEventListener("pointercancel", pointerReleased);
      releaseAll();
    };
  }, [release, releaseAll, keepHeld]);
  useEffect(() => {
    if (!enabled) releaseAll();
  }, [enabled, releaseAll]);
  return {
    active,
    press,
    release,
    enabled,
  };
}
