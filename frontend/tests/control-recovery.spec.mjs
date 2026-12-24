import { test, expect } from '@playwright/test';

// Every connection is intercepted: no backend, database or robot is involved. Covers the ways
// operators used to lose control or be signed out although nothing was wrong with the robot.
const admin = { id: 'a', email: 'admin@example.test', full_name: 'Test Admin', role: 'ADMIN',
  permissions: ['view_data', 'operate_robot', 'edit_settings', 'manage_users', 'emergency_stop'] };
const CONTROL_ID = 'c'.repeat(32);

async function console_(page, { path = '/manual-control' } = {}) {
  const robot = { owner: null, claims: 0, releases: 0, commands: [], sockets: [], heartbeat: null, telemetry: true, me: 200, claimFailures: 0, result: null };
  const frame = () => ({
    source: 'live', timestamp: new Date().toISOString(), events: [],
    status: { state: robot.owner ? robot.owner.toUpperCase() : 'STOPPED', robot: 'PBL6-01', hardwareConnected: true, rosConnected: true,
      ownership: robot.owner, battery: null, voltage: null, temperature: null, moving: false, controlVerified: true },
    control: { enabled: true, ready: true, state: 'STOPPED', reason: 'Ready', limits: [.2, .2, 1], requestedStopId: null, outputZeroObserved: false, physicalStopConfirmed: false },
    telemetry: { velocity: null, commanded: null, pose: { x: .5, y: .5, yaw: 0 }, odomPose: null, wheels: [], imu: null, lidar: null, tracks: [],
      camera: { rgb: false, depth: false, fps: null, rgbUrl: null, depthUrl: null },
      map: { width: 20, height: 20, resolution: .1, origin: { x: 0, y: 0, yaw: 0 }, frame: 'map', cells: Array(400).fill(0) },
      navigation: { mapping: true, localized: true, nav2: true, status: 'Ready', goal: null, poseAvailable: true, activeGoalId: null,
        cancellation: null, acquireEnabled: !robot.owner, goalSubmissionEnabled: robot.owner === 'autonomous', result: robot.result } },
    bridge: { provider: 'jetson_ros', connected: true, rosDomainId: '0', nodes: [], diagnostics: {}, error: null, link: 'LIVE' }, sensors: {},
  });
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url()).pathname;
    const reply = (json, status = 200) => route.fulfill({ status, json });
    if (url === '/api/auth/me') return robot.me === 200 ? reply(admin) : reply({ detail: 'x' }, robot.me);
    if (url === '/api/robot/telemetry') return robot.telemetry ? reply(frame()) : reply({ detail: 'down' }, 503);
    if (url === '/api/notifications') return reply({ user_id: 'a', items: [], total: 0, unread_count: 0, as_of: new Date().toISOString() });
    if (url === '/api/control/session') return reply({ authenticated: true, csrf: 't', parallelFrames: true });
    if (url === '/api/control/claim') {
      robot.claims++;
      if (robot.claimFailures-- > 0) return reply({ detail: 'Jetson operation unavailable; ownership must be reacquired' }, 503);
      robot.owner = route.request().postDataJSON().source;
      return reply({ acquired: true, controlId: CONTROL_ID, validForMs: 1000, backendTimeMs: Date.now() });
    }
    if (url === '/api/control/heartbeat' || url === '/api/control/command') {
      if (url.endsWith('command')) robot.commands.push(route.request().postDataJSON());
      return robot.heartbeat ? robot.heartbeat(reply) : reply({ accepted: true, backendTimeMs: Date.now() });
    }
    if (url === '/api/control/goal') return reply({ message: 'ok' });
    if (url === '/api/control/release') { robot.releases++; robot.owner = null; return reply({ released: true }); }
    if (url === '/api/control/stop') return robot.stop ? robot.stop(reply) : reply({ delivered: true, message: 'STOP requested' });
    return reply({ detail: 'Unhandled test request' }, 501);
  });
  await page.routeWebSocket('**/ws/telemetry*', ws => {
    const timer = setInterval(() => ws.send(JSON.stringify(frame())), 100);
    ws.onClose(() => clearInterval(timer));
    robot.sockets.push(() => { clearInterval(timer); ws.close({ code: 1013 }); });
  });
  await page.goto(path);
  return robot;
}
const forward = page => page.getByRole('button', { name: 'Tiến (W)', exact: true });
const take = async page => { await page.getByRole('button', { name: 'Nhận quyền lái', exact: true }).click(); await expect(forward(page)).toBeEnabled(); };
const toast = page => page.locator('.toast');

test('a dropped link stops the robot, takes control back by itself and never resumes motion', async ({ page }) => {
  const robot = await console_(page);
  await take(page);
  await page.keyboard.down('w');
  await expect.poll(() => robot.commands.at(-1)?.vx).toBeGreaterThan(0);
  robot.claimFailures = 1; // The first attempt still hits the bad link.
  robot.heartbeat = reply => { robot.owner = null; return reply({ detail: 'Control dead-man expired' }, 423); };
  await expect(toast(page)).toContainText('robot đã dừng');
  await expect(page.locator('body')).not.toContainText(/HTTP 4|dead-man/);
  robot.heartbeat = null;
  robot.commands.length = 0;
  await expect(toast(page)).toContainText('Đã lấy lại quyền lái', { timeout: 8000 });
  await expect(forward(page)).toBeEnabled();
  expect(robot.claims).toBe(3);
  await page.waitForTimeout(400); // W is still physically held.
  expect(robot.commands.filter(command => command.vx !== 0)).toEqual([]);
  await page.keyboard.up('w');
  await expect(toast(page)).toHaveCount(0, { timeout: 7000 }); // Messages hide by themselves.
});

test('leaving the window or a telemetry reconnect stops motion but keeps control', async ({ page }) => {
  const robot = await console_(page);
  await take(page);
  await page.keyboard.down('w');
  await expect.poll(() => robot.commands.at(-1)?.vx).toBeGreaterThan(0);
  await page.evaluate(() => window.dispatchEvent(new Event('blur')));
  await expect.poll(() => robot.commands.at(-1)?.vx).toBe(0);
  await page.keyboard.up('w');
  const sockets = robot.sockets.length;
  robot.sockets.at(-1)();
  await expect.poll(() => robot.sockets.length).toBeGreaterThan(sockets);
  await expect(forward(page)).toBeEnabled();
  await expect(page.getByText('Bạn đang lái')).toBeVisible();
  expect(robot.claims).toBe(1);
  expect(robot.releases).toBe(0);
});

test('keys: the last one still held drives, and nothing moves once all are up', async ({ page }) => {
  const robot = await console_(page);
  await take(page);
  const last = () => { const { vx, vy, wz } = robot.commands.at(-1) ?? {}; return [vx, vy, wz].map(v => Math.sign(v ?? 0)); };
  const still = async () => { await page.waitForTimeout(250); const n = robot.commands.length; await page.waitForTimeout(250);
    return { last: last(), more: robot.commands.slice(n).filter(c => c.vx || c.vy || c.wz).length }; };
  await page.keyboard.down('w');
  await expect.poll(last).toEqual([1, 0, 0]);
  await page.keyboard.down('a');
  await expect.poll(last).toEqual([0, 1, 0]);
  await page.keyboard.up('a');
  await expect.poll(last).toEqual([1, 0, 0]);
  // Changing the speed with the mouse does not let go of the keyboard.
  await page.getByRole('button', { name: '50%' }).click();
  await expect.poll(() => robot.commands.at(-1).vx).toBeCloseTo(.1);
  await page.keyboard.up('w');
  expect(await still()).toEqual({ last: [0, 0, 0], more: 0 });
  // Fast rolls: a new key right after a release must not leave the old one stuck.
  for (const [first, second] of [['w', 'd'], ['a', 's'], ['q', 'w']]) {
    await page.keyboard.down(first);
    await page.keyboard.up(first);
    await page.keyboard.down(second);
    await page.waitForTimeout(120);
    await page.keyboard.up(second);
    expect(await still()).toEqual({ last: [0, 0, 0], more: 0 });
  }
  await page.keyboard.down('w');
  await page.mouse.move(5, 5);
  await page.keyboard.up('w');
  await page.mouse.down();
  await page.mouse.up();
  expect(await still()).toEqual({ last: [0, 0, 0], more: 0 });
});

test('STOP pressed by somebody else ends control and is never undone by the reconnect', async ({ page }) => {
  const robot = await console_(page);
  await take(page);
  robot.heartbeat = reply => { robot.owner = null; return reply({ detail: 'Operator STOP requested' }, 409); };
  await expect(toast(page)).toContainText('Robot đã bị dừng');
  robot.heartbeat = null;
  await page.waitForTimeout(3000);
  expect(robot.claims).toBe(1);
  await expect(page.getByRole('button', { name: 'Nhận quyền lái', exact: true })).toBeEnabled();
});

test('Space always stops, even when a drive key has focus', async ({ page }) => {
  const robot = await console_(page);
  await take(page);
  await forward(page).focus();
  await page.keyboard.press('Space');
  await expect(toast(page)).toContainText('Đã gửi STOP');
  await expect(forward(page)).toBeDisabled();
  expect(robot.commands.filter(command => command.vx !== 0)).toEqual([]);
});

test('an undelivered STOP is the only message that waits for the operator', async ({ page }) => {
  const robot = await console_(page, { path: '/' });
  robot.stop = reply => reply({ delivered: false, message: 'Jetson unreachable' });
  await page.getByRole('button', { name: 'STOP', exact: true }).click();
  const alert = page.getByRole('alert').filter({ hasText: 'STOP không tới được robot' });
  await expect(alert).toBeVisible();
  await page.waitForTimeout(8500);
  await expect(alert).toBeVisible();
  await alert.getByRole('button', { name: 'Đóng thông báo' }).click();
  await expect(alert).toHaveCount(0);
});

test('one click on Go takes control, sends the goal and announces the result once', async ({ page }) => {
  const robot = await console_(page, { path: '/mapping-navigation' });
  const go = page.getByRole('button', { name: 'Đi tới', exact: true });
  await expect(go).toBeDisabled();
  const map = await page.locator('.map-viewer canvas').boundingBox();
  await page.mouse.click(map.x + map.width * .6, map.y + map.height * .4);
  await go.click();
  await expect(page.getByRole('button', { name: 'Hủy hành trình' })).toBeVisible();
  expect(robot.claims).toBe(1);
  robot.heartbeat = reply => { robot.owner = null; robot.result = 'Succeeded'; return reply({ accepted: false, ended: true, navigationResult: 'Succeeded' }); };
  await expect(toast(page)).toHaveText(/Robot đã đến mục tiêu/);
  await expect(toast(page)).toHaveCount(1);
  await expect(go).toBeEnabled(); // The next goal is one click away.
});

test('a server hiccup never shows the sign-in page; an ended session explains itself and returns', async ({ page }) => {
  const robot = await console_(page, { path: '/sensors-telemetry' });
  await expect(page.locator('.topbar')).toBeVisible();
  robot.me = 503;
  await page.reload();
  await expect(page.getByText('Máy chủ chưa trả lời')).toBeVisible();
  await expect(page).toHaveURL(/sensors-telemetry$/);
  robot.me = 200;
  await expect(page.locator('.topbar')).toBeVisible({ timeout: 5000 });
  robot.me = 401;
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByText('Phiên đăng nhập đã hết hạn.')).toBeVisible();
  robot.me = 200;
  await page.route('**/api/auth/login', route => route.fulfill({ json: admin }));
  await page.getByLabel('Email', { exact: true }).fill('admin@example.test');
  await page.getByLabel('Mật khẩu', { exact: true }).fill('x');
  await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
  await expect(page).toHaveURL(/sensors-telemetry$/);
});

test('no room-recognition interface is left on any page', async ({ page }) => {
  const requests = [];
  page.on('request', request => requests.push(request.url()));
  await console_(page, { path: '/mapping-navigation' });
  for (const name of ['Bản đồ & Điều hướng', 'Giám sát AI', 'Tổng quan']) {
    await page.getByRole('link', { name, exact: true }).click();
    await expect(page.locator('main')).not.toContainText(/OCR|nhận diện phòng|số phòng/i);
  }
  expect(requests.filter(url => url.includes('room-captures'))).toEqual([]);
});
