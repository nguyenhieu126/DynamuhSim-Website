import { test, expect } from '@playwright/test';
const isolated = process.env.PBL6_E2E_RBAC === 'isolated-local'
  && /^http:\/\/127\.0\.0\.1:5174\/?$/.test(process.env.PBL6_TEST_URL || '');
test.skip(!isolated, 'Requires the isolated local e2e_app with test roles and stub SMTP');
async function login(page, role) {
  await page.goto('/login');
  await page.getByLabel('Email', {exact:true}).fill(`${role}@example.com`);
  await page.getByLabel('Password', {exact:true}).fill('Test-Only-Admin-2026!');
  await page.getByRole('button', {name:'Sign In',exact:true}).click();
  await expect(page.locator('.topbar')).toBeVisible();
}
for (const role of ['operator', 'viewer']) {
  test(`${role} cannot manage accounts or modify settings; viewing and theme remain available`, async ({ page }) => {
    await login(page, role);
    await expect(page.getByRole('link', {name:'Manage Users',exact:true})).toHaveCount(0);
    await page.goto('/manage-users');
    await expect(page.getByText('Access denied',{exact:true})).toBeVisible();
    expect((await page.request.get('/api/admin/users')).status()).toBe(403);
    await page.goto('/settings');
    const name=page.getByLabel('Robot Name',{exact:true});
    await expect(name).toBeDisabled();
    await expect(page.getByLabel('Maximum Speed',{exact:true})).toBeDisabled();
    await expect(page.getByRole('button',{name:'Save Changes',exact:true})).toBeDisabled();
    await expect(page.getByRole('button',{name:'Reset',exact:true})).toBeDisabled();
    const original=(await (await page.request.get('/api/settings')).json());
    const response=await page.request.put('/api/settings',{headers:{Origin:'http://127.0.0.1:5174'},data:{...original,robotName:'Forbidden mutation'}});
    expect(response.status()).toBe(403);
    const writes=[]; page.on('request', request=>{ if(request.method()==='PUT') writes.push(request.url()); });
    // Removing disabled in DevTools must not enable the component's save handler.
    await name.evaluate(input=>{ input.disabled=false; });
    await name.fill('Forbidden local edit');
    await page.locator('form.page-stack').evaluate(form=>form.requestSubmit());
    await expect(page.getByRole('alert')).toContainText('Only Administrators');
    expect(writes).toEqual([]);
    expect(await (await page.request.get('/api/settings')).json()).toEqual(original);
    await page.getByRole('button',{name:'Dark',exact:true}).click();
    await expect(page.locator('html')).toHaveClass(/dark/);
    await page.getByRole('button',{name:'Light',exact:true}).click();
  });
}
test('Viewer cannot claim, drive with keys, change goals or persist maps, even after DOM tampering', async ({ page })=>{
  await login(page,'viewer');
  await page.goto('/manual-control');
  await expect(page.getByRole('button',{name:'Manual',exact:true})).toHaveCount(0);
  const claim=page.getByRole('button',{name:'Enable demo control',exact:true});
  await expect(claim).toBeDisabled();
  await expect(page.getByRole('button',{name:'Forward (W)',exact:true})).toBeDisabled();
  await expect(page.getByLabel('Speed',{exact:false})).toBeDisabled();
  await claim.evaluate(button=>{button.disabled=false;});
  await claim.click();
  await page.locator('h2').first().click();
  await page.keyboard.down('w');
  await expect(page.locator('.velocity-list strong').first()).toContainText('0.00');
  await page.keyboard.up('w');
  await expect(page.getByRole('button',{name:'Release control',exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'STOP',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'No physical stop'})).toBeVisible();
  await page.goto('/mapping-navigation');
  for(const name of ['Preview Goal','Save Map','Load Map','Cancel Goal']) await expect(page.getByRole('button',{name,exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Zoom in',exact:true})).toBeEnabled();
  const save=page.getByRole('button',{name:'Save Map',exact:true});
  await save.evaluate(button=>{button.disabled=false;}); await save.click();
  expect(await page.evaluate(()=>localStorage.getItem('pbl6-demo-map'))).toBeNull();
  await page.goto('/ai-monitoring'); await expect(page.getByRole('heading',{name:'AI Monitoring',exact:true})).toBeVisible();
  await page.goto('/sensors-telemetry'); await expect(page.getByRole('heading',{name:'Sensors & Telemetry',exact:true})).toBeVisible();
  expect((await page.request.get('/api/robot/telemetry')).status()).toBe(200);
});
test('Operator can operate demo motion/navigation and STOP but has no Admin grants', async ({page})=>{
  await login(page,'operator'); await page.goto('/manual-control');
  await page.getByRole('button',{name:'Enable demo control',exact:true}).click();
  const forward=page.getByRole('button',{name:'Forward (W)',exact:true}); await expect(forward).toBeEnabled();
  await page.locator('h2').first().click(); await page.keyboard.down('w');
  await expect(page.locator('.velocity-list strong').first()).toContainText('0.48');
  await page.keyboard.up('w');
  await expect(page.locator('.velocity-list strong').first()).toContainText('0.00');
  await page.getByRole('button',{name:'STOP',exact:true}).click();
  await page.goto('/mapping-navigation');
  await page.getByRole('button',{name:'Preview Goal',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'no Nav2 goal was sent'})).toBeVisible();
  await page.getByRole('button',{name:'STOP',exact:true}).click();
  await expect(page.getByRole('button',{name:'Cancel Goal',exact:true})).toBeDisabled();
  expect((await page.request.get('/api/auth/me')).status()).toBe(200);
});
test('Admin saves shared server configuration; Viewer reads the same saved value', async ({page,browser})=>{
  await login(page,'admin');
  await expect(page.getByRole('link',{name:'Manage Users',exact:true})).toBeVisible();
  await page.goto('/settings'); const name=page.getByLabel('Robot Name',{exact:true});
  const sharedName = `RBAC ${Date.now()}`;
  await expect(name).toBeEnabled(); await name.fill(sharedName);
  await page.getByRole('button',{name:'Save Changes',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'saved on the server'})).toBeVisible();
  await page.reload(); await expect(name).toHaveValue(sharedName);
  const context=await browser.newContext();
  try {
    const viewer=await context.newPage(); await login(viewer,'viewer'); await viewer.goto('/settings');
    await expect(viewer.getByLabel('Robot Name',{exact:true})).toHaveValue(sharedName);
    await expect(viewer.getByLabel('Robot Name',{exact:true})).toBeDisabled();
    await viewer.setViewportSize({width:390,height:844});
    expect(await viewer.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await viewer.screenshot({path:'test-results/viewer-settings-mobile.png',fullPage:true,animations:'disabled'});
  } finally { await context.close(); }
});
