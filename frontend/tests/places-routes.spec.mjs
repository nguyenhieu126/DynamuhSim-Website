import { test, expect } from '@playwright/test';

// Saved places and multi-stop routes against a fully intercepted backend: no robot is involved.
const user = (role) => ({ id: role, email: 'user@example.test', full_name: 'Test User', role,
  permissions: role === 'VIEWER' ? ['view_data', 'emergency_stop'] : ['view_data', 'operate_robot', 'emergency_stop'] });
const SIZE = 40, RES = .1;
// A wall along x = 2.0 .. 2.2 m.
const cells = Array.from({ length: SIZE * SIZE }, (_, i) => [20, 21].includes(i % SIZE) ? 100 : 0);

async function openMap(page, { role = 'OPERATOR', places = [] } = {}) {
  const robot = { owner: null, claims: [], goals: [], stopped: false, end: null, fail: null, places, writes: [] };
  const frame = () => ({
    source: 'live', timestamp: new Date().toISOString(), events: [],
    status: { state: robot.owner ? robot.owner.toUpperCase() : 'STOPPED', robot: 'PBL6-01', hardwareConnected: true, rosConnected: true,
      ownership: robot.owner, battery: null, voltage: null, temperature: null, moving: false, controlVerified: true },
    control: { enabled: true, ready: true, state: 'STOPPED', reason: 'Ready', limits: [.2, .2, 1], requestedStopId: null, outputZeroObserved: false, physicalStopConfirmed: false },
    telemetry: { velocity: null, commanded: null, pose: { x: .5, y: .5, yaw: 0 }, odomPose: null, wheels: [], imu: null, lidar: null, tracks: [],
      camera: { rgb: false, depth: false, fps: null, rgbUrl: null, depthUrl: null },
      map: { width: SIZE, height: SIZE, resolution: RES, origin: { x: 0, y: 0, yaw: 0 }, frame: 'map', cells },
      rooms: [{ name: '101', x: 1, y: 1, yaw: 90 }, { name: '102', x: 3, y: 3, yaw: 0 }],
      navigation: { mapping: true, localized: true, nav2: true, status: 'Ready', goal: null, poseAvailable: true, activeGoalId: null,
        cancellation: null, acquireEnabled: !robot.owner, goalSubmissionEnabled: robot.owner === 'autonomous', result: null } },
    bridge: { provider: 'jetson_ros', connected: true, rosDomainId: '0', nodes: [], diagnostics: {}, error: null, link: 'LIVE' }, sensors: {},
  });
  await page.route('**/api/**', (route) => {
    const request = route.request(), url = new URL(request.url()).pathname, method = request.method();
    const reply = (json, status = 200) => route.fulfill({ status, json });
    if (url === '/api/auth/me') return reply(user(role));
    if (url === '/api/robot/telemetry') return reply(frame());
    if (url === '/api/notifications') return reply({ user_id: role, items: [], total: 0, unread_count: 0, as_of: new Date().toISOString() });
    if (url.startsWith('/api/places')) {
      const id = url.split('/')[3];
      if (method === 'GET') return reply(robot.places);
      const body = method === 'DELETE' ? null : request.postDataJSON();
      robot.writes.push([method, id, body]);
      if (body && robot.places.some((place) => place.name === body.name)) return reply({ detail: 'A place with this name already exists on this map.' }, 409);
      if (method === 'POST') { const place = { id: `p${robot.writes.length}`, createdBy: 'x', createdAt: 'x', ...body }; robot.places.push(place); return reply(place, 201); }
      if (method === 'PUT') { const place = robot.places.find((item) => item.id === id); place.name = body.name; return reply(place); }
      robot.places = robot.places.filter((place) => place.id !== id);
      return route.fulfill({ status: 204 });
    }
    if (url === '/api/control/session') return reply({ authenticated: true, csrf: 't', parallelFrames: true });
    if (url === '/api/control/claim') {
      const claim = request.postDataJSON();
      robot.claims.push(claim);
      // The real server refuses to continue a run once anybody pressed STOP.
      if (claim.resume && robot.stopped) return reply({ detail: 'Operator STOP requested' }, 409);
      robot.stopped = false;
      robot.owner = claim.source;
      return reply({ acquired: true, controlId: 'c'.repeat(32), validForMs: 3000, backendTimeMs: Date.now() });
    }
    if (url === '/api/control/heartbeat') {
      if (robot.fail) { const failure = robot.fail; robot.fail = null; robot.owner = null; return reply(...failure); }
      if (!robot.end) return reply({ accepted: true, backendTimeMs: Date.now() });
      const navigationResult = robot.end; robot.end = null; robot.owner = null;
      return reply({ accepted: false, ended: true, reason: 'Navigation finished', navigationResult });
    }
    if (url === '/api/control/goal') { robot.goals.push(request.postDataJSON()); return reply({ message: 'ok' }); }
    if (url === '/api/control/release') { robot.owner = null; return reply({ released: true }); }
    if (url === '/api/control/stop') { robot.stopped = true; robot.owner = null; return reply({ delivered: true, message: 'STOP requested' }); }
    return reply({ detail: 'Unhandled test request' }, 501);
  });
  await page.routeWebSocket('**/ws/telemetry*', (ws) => {
    const timer = setInterval(() => ws.send(JSON.stringify(frame())), 100);
    ws.onClose(() => clearInterval(timer));
  });
  await page.goto('/mapping-navigation');
  await expect(page.locator('.map-viewer canvas')).toBeVisible();
  return robot;
}
const button = (page, name) => page.getByRole('button', { name, exact: true });
const click = async (page, x, y) => {
  const box = await page.locator('.map-viewer canvas').boundingBox(), side = Math.min(box.width, box.height), scale = side / (SIZE * RES);
  await page.mouse.click(box.x + (box.width - side) / 2 + x * scale, box.y + (box.height + side) / 2 - y * scale);
};
const stops = (page) => page.locator('.stop-list li span');
const arrive = async (robot, count) => {
  await expect.poll(() => robot.goals.length).toBe(count);
  robot.end = 'Succeeded';
};
async function planRoute(page, pause) {
  await button(page, 'Nhiều điểm').click();
  await button(page, 'Thêm Phòng 101 vào lộ trình').click();
  await click(page, 1, 3);
  await button(page, 'Thêm Phòng 102 vào lộ trình').click();
  await page.getByLabel('Nghỉ ở mỗi điểm').fill(String(pause));
  await expect(stops(page)).toHaveText(['Phòng 101', 'x 1.0, y 3.0', 'Phòng 102']);
}

test('a room name drives there; places are saved, renamed, deleted and restored', async ({ page }) => {
  const robot = await openMap(page);
  await expect(page.locator('.map-marks g')).toHaveText(['Phòng 101', 'Phòng 102']);
  await button(page, 'Đi tới Phòng 101').click();
  await arrive(robot, 1);
  expect(robot.goals[0]).toEqual({ x: 1, y: 1, yaw: 90 });
  await expect(page.locator('.toast')).toContainText('Robot đã đến mục tiêu');

  await button(page, 'Lưu điểm mới').click();
  await page.getByLabel('Tên điểm').fill('Bàn 3');
  await expect(page.locator('.place-form p')).toHaveText('x 0.50, y 0.50, hướng 0°');
  await button(page, 'Chọn trên bản đồ').click();
  await click(page, 2.1, 1);
  await expect(page.locator('.place-form p')).toHaveText('Điểm này nằm trong tường.');
  await expect(button(page, 'Lưu điểm')).toBeDisabled();
  await click(page, 3, 1);
  await button(page, 'Lưu điểm').click();
  await expect(button(page, 'Đi tới Bàn 3')).toBeEnabled();
  expect(robot.writes[0][2].x).toBeCloseTo(3, 1);
  expect(robot.goals).toHaveLength(1); // Picking a place to save never moves the robot.

  await button(page, 'Sửa').click();
  await page.getByLabel('Tên của Bàn 3').fill('Bàn 4');
  await page.getByLabel('Tên của Bàn 3').press('Enter');
  await button(page, 'Xóa Bàn 4').click();
  await expect(page.locator('.places')).not.toContainText('Bàn 4');
  await button(page, 'Hoàn tác').click();
  await button(page, 'Xong').click();
  await expect(button(page, 'Đi tới Bàn 4')).toBeEnabled();
  expect(robot.writes.map(([method]) => method)).toEqual(['POST', 'PUT', 'DELETE', 'POST']);
});

test('a refused name is explained and clears once it is corrected; other maps stay hidden', async ({ page }) => {
  const map = '40x40@0.100|0.00,0.00,0.0';
  await openMap(page, { places: [{ id: '1', name: 'Bàn 3', x: 1, y: 2, yaw: 0, map }, { id: '2', name: 'Tầng 2', x: 1, y: 2, yaw: 0, map: 'other' }] });
  await expect(page.locator('.places')).toContainText('1 điểm khác thuộc bản đồ khác');
  await expect(button(page, 'Đi tới Tầng 2')).toHaveCount(0);
  await button(page, 'Lưu điểm mới').click();
  await page.getByLabel('Tên điểm').fill('Bàn 3');
  await button(page, 'Lưu điểm').click();
  await expect(page.locator('.place-form p')).toHaveText('Đã có điểm trùng tên trên bản đồ này.');
  await page.getByLabel('Tên điểm').fill('Bàn 5');
  await expect(page.locator('.place-form p')).toHaveText('x 0.50, y 0.50, hướng 0°');
});

test('a viewer sees the names but cannot drive or change anything', async ({ page }) => {
  await openMap(page, { role: 'VIEWER' });
  await expect(button(page, 'Đi tới Phòng 101')).toBeDisabled();
  await expect(button(page, 'Lưu điểm mới')).toHaveCount(0);
});

test('a route visits every stop in order and only its last goal is announced by the server', async ({ page }) => {
  const robot = await openMap(page);
  await planRoute(page, 0);
  await click(page, 2.1, 1); // Inside the wall.
  await expect(page.locator('.toast')).toContainText('Điểm này nằm trong tường.');
  await button(page, 'Đưa điểm 3 lên trước').click();
  await expect(stops(page)).toHaveText(['Phòng 101', 'Phòng 102', 'x 1.0, y 3.0']);
  await button(page, 'Chạy 3 điểm').click();
  await arrive(robot, 1);
  await expect(page.locator('.control-chip')).toContainText('Lộ trình 2/3');
  await arrive(robot, 2);
  await arrive(robot, 3);
  await expect(page.locator('.toast').filter({ hasText: 'Đã đi hết lộ trình' })).toBeVisible();
  expect(robot.goals.map((goal) => [Math.round(goal.x), Math.round(goal.y), goal.waypoint])).toEqual([[1, 1, true], [3, 3, true], [1, 3, undefined]]);
  // Only the first claim is a new decision; the rest may be refused after somebody's STOP.
  expect(robot.claims.map((claim) => claim.resume === true)).toEqual([false, true, true]);
  await expect(button(page, 'Chạy 3 điểm')).toBeEnabled(); // The plan is kept for the next time.
  await page.reload();
  await button(page, 'Nhiều điểm').click();
  await expect(stops(page)).toHaveCount(3);
  await page.waitForTimeout(500);
  expect(robot.goals).toHaveLength(3);
});

test('a paused route waits, then goes on from the same stop', async ({ page }) => {
  const robot = await openMap(page);
  await planRoute(page, 0);
  await button(page, 'Chạy 3 điểm').click();
  await arrive(robot, 1);
  await expect.poll(() => robot.goals.length).toBe(2);
  await page.locator('.map-panel').getByRole('button', { name: 'Tạm dừng' }).click();
  await expect(page.locator('.map-panel')).toContainText('Dừng ở điểm 2/3. Bạn đã tạm dừng lộ trình.');
  await page.waitForTimeout(800);
  expect(robot.goals).toHaveLength(2);
  expect(robot.owner).toBeNull();
  await button(page, 'Đi tiếp').click();
  await expect.poll(() => robot.goals.length).toBe(3);
  expect(robot.goals[2]).toEqual(robot.goals[1]);
  await page.locator('.control-chip').getByRole('button', { name: 'Tạm dừng' }).click();
  await button(page, 'Bỏ lộ trình').click();
  await expect(button(page, 'Chạy 3 điểm')).toBeEnabled();
});

test("somebody else's STOP between two stops ends the route", async ({ page }) => {
  const robot = await openMap(page);
  await planRoute(page, 1);
  await button(page, 'Chạy 3 điểm').click();
  await arrive(robot, 1);
  await expect(page.locator('.map-panel')).toContainText('Đang nghỉ, sắp đi tới');
  robot.stopped = true;
  await expect(page.locator('.map-panel')).toContainText('Dừng ở điểm 2/3. Robot đã bị dừng.');
  await page.waitForTimeout(1500);
  expect(robot.goals).toHaveLength(1);
});

test('a stop that fails or a lost link holds the route and says why', async ({ page }) => {
  const robot = await openMap(page);
  await planRoute(page, 0);
  await button(page, 'Chạy 3 điểm').click();
  await expect.poll(() => robot.goals.length).toBe(1);
  robot.end = 'Aborted';
  await expect(page.locator('.toast')).toContainText('Lộ trình dừng ở điểm 1/3');
  await button(page, 'Đi tiếp').click();
  await expect.poll(() => robot.goals.length).toBe(2);
  robot.fail = [{ detail: 'Control dead-man expired' }, 423];
  await expect(page.locator('.map-panel')).toContainText('Dừng ở điểm 1/3. ');
  await expect(page.locator('body')).not.toContainText(/HTTP 4|dead-man/);
  await page.waitForTimeout(1200);
  expect(robot.goals).toHaveLength(2);
});
