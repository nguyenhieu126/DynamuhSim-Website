import { afterEach, describe, expect, it, vi } from "vitest";
import type { OccupancyGrid } from "../types/robot";
import { mapKey, placesApi, pointProblem, spotsOn } from "./places";

const grid = (cells: number[], extra: Partial<OccupancyGrid> = {}): OccupancyGrid =>
  ({ width: 3, height: 2, resolution: 1, origin: { x: 0, y: 0, yaw: 0 }, frame: "map", cells, ...extra });
const at = (x: number, y: number) => ({ x, y, yaw: 0 });

describe("saved places", () => {
  it("offers a place only on the map it was saved on, rooms first", () => {
    const here = mapKey(grid([0, 0, 0, 0, 0, 0]))!, other = mapKey(grid([0, 0, 0, 0, 0, 0], { origin: { x: -1, y: 0, yaw: 0 } }))!;
    expect(other).not.toBe(here);
    const place = (id: string, name: string, map: string) => ({ id, name, map, x: 1, y: 1, yaw: 0 });
    const spots = spotsOn(here, [place("1", "Trạm sạc", here), place("2", "Bàn 10", here), place("3", "Bàn 2", here), place("4", "Khác", other)],
      [{ name: "102", x: 2, y: 1, yaw: 90 }, { name: "Kho", x: 1, y: 0, yaw: 0 }, { name: "101", x: 0, y: 0, yaw: 0 }]);
    expect(spots.map((spot) => spot.name)).toEqual(["Kho", "Phòng 101", "Phòng 102", "Bàn 2", "Bàn 10", "Trạm sạc"]);
    expect(spots[1]).toMatchObject({ key: "room:101", kind: "room", x: 0, y: 0 });
    expect(spotsOn(null, [place("1", "Trạm sạc", here)], undefined)).toEqual([]);
  });

  it("explains why a point cannot be a destination", () => {
    const map = grid([0, 100, -1, 0, 0, 0]);
    expect(pointProblem(at(0.5, 0.5), map)).toBeNull();
    expect(pointProblem(at(1.5, 0.5), map)).toMatch("trong tường");
    expect(pointProblem(at(2.5, 0.5), map)).toMatch("ngoài vùng");
    expect(pointProblem(at(-0.1, 0.5), map)).toMatch("ngoài vùng");
    expect(pointProblem(at(0.5, 2.1), map)).toMatch("ngoài vùng");
    expect(pointProblem(at(0.5, 1.5), map, grid([0, 0, 0, 100, 0, 0]))).toMatch("vùng cấm");
    // A map turned by 90 degrees: its x axis points along world y.
    const turned = grid([0, 100, 0, 0, 0, 0], { origin: { x: 5, y: 5, yaw: 90 } });
    expect(pointProblem(at(4.5, 6.5), turned)).toMatch("trong tường");
    expect(pointProblem(at(4.5, 5.5), turned)).toBeNull();
  });
});

describe("saved places requests", () => {
  afterEach(() => vi.unstubAllGlobals());
  const answer = (status: number, body: unknown) => vi.stubGlobal("fetch", vi.fn(async () => new Response(status === 204 ? null : JSON.stringify(body), { status })));

  it("sends only the position and refuses a malformed list", async () => {
    answer(201, {});
    await placesApi.add("Bàn 3", { ...at(1, 2), name: "x" } as never, "m");
    expect(JSON.parse(vi.mocked(fetch).mock.calls[0][1]!.body as string)).toEqual({ name: "Bàn 3", x: 1, y: 2, yaw: 0, map: "m" });
    answer(200, [{ id: "1", name: "A", map: "m", x: "1", y: 0, yaw: 0 }]);
    await expect(placesApi.list()).rejects.toThrow("không hợp lệ");
  });

  it("answers in Vietnamese", async () => {
    answer(409, { detail: "A place with this name already exists on this map." });
    await expect(placesApi.rename("1", "A")).rejects.toThrow("Đã có điểm trùng tên trên bản đồ này.");
    answer(422, { detail: [] });
    await expect(placesApi.rename("1", "")).rejects.toThrow("Tên phải có từ 1 đến 40 ký tự.");
    answer(204, null);
    await expect(placesApi.remove("1")).resolves.toBeNull();
  });
});
