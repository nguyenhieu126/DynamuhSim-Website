import { test, expect } from '@playwright/test';

// Fake ROS/HTTP integration only. Account authorization is tested separately
// against isolated PostgreSQL; never connect these fixtures to a robot.
test.beforeEach(async ({ page }) => {
  await page.route('**/api/auth/me', route => route.fulfill({json:{id:'test-admin',email:'admin@example.com',full_name:'Hardware Test Admin',role:'ADMIN',permissions:['view_data','operate_robot','edit_settings','manage_users','emergency_stop']}}));
  await page.route('**/api/settings', route => route.fulfill({json:{robotName:'PBL6-01',language:'English',maxSpeed:.8,maxAcceleration:.5,wheelRadius:.048,robotLength:.32,robotWidth:.3,commandTimeout:.5,watchdogTimeout:.8,safetySpeed:.3,imuRate:50,lidarRate:10,cameraFps:30,aiModel:'YOLOv8 (Human Detection)',confidence:.5,tracking:true,prediction:true,autoStop:true}}));
});

function frame() {
  return {
    source: 'live', timestamp: new Date().toISOString(),
    status: {state:'STOPPED',robot:'PBL6-01',hardwareConnected:true,rosConnected:true,ownership:null,battery:null,voltage:null,temperature:null,moving:null,controlVerified:false},
    telemetry: {velocity:null,commanded:null,pose:null,odomPose:null,wheels:[],
      imu:{acceleration:[1,2,9.81],angular:[.1,.2,.3],orientation:null},lidar:null,
      camera:{rgb:false,depth:false,fps:null,rgbUrl:null,depthUrl:null},tracks:[],
      map:{width:2,height:2,resolution:.05,origin:{x:0,y:0,yaw:0},frame:'map',cells:[-1,0,100,0]},
      navigation:{mapping:false,localized:false,nav2:false,status:'No observed goal',goal:null,poseAvailable:false,activeGoalId:null,cancellation:'Not requested',goalSubmissionEnabled:false}},
    sensors:{imu:{available:true,valid:true,updatedAt:new Date().toISOString(),ageMs:10,reason:'OK',topic:'/dynamuhsim/imu/data_raw',type:'sensor_msgs/msg/Imu'},lidar:{available:false,valid:false,updatedAt:null,ageMs:null,reason:'No data received',topic:'/scan',type:'sensor_msgs/msg/LaserScan'}},
    bridge:{provider:'jetson_ros',connected:true,rosDomainId:'0',nodes:['dynamuhsim_base'],diagnostics:{},error:null},events:[]
  };
}

test('partial live telemetry renders on all pages, fresh sensors survive missing ones, movement stays locked', async ({page}) => {
  const errors=[];page.on('pageerror', e=>errors.push(e.message));
  let current=frame();
  await page.route('**/api/robot/telemetry', route=>route.fulfill({json:{...current,timestamp:new Date().toISOString()}}));
  await page.routeWebSocket('**/ws/telemetry', socket=>{
    const timer=setInterval(()=>socket.send(JSON.stringify({...current,timestamp:new Date().toISOString()})),400);
    socket.onClose(()=>clearInterval(timer));
  });
  await page.route('**/api/control/stop', route=>route.fulfill({json:{requested:true,acknowledged:false,simulated:false,message:'STOP requested; physical STOP unconfirmed'}}));
  await page.goto('/');
  await page.getByRole('combobox',{name:'Data source',exact:true}).selectOption('live');
  await expect(page.locator('.metric').nth(1)).toContainText('N/A');
  await expect(page.locator('canvas')).toBeVisible();
  await expect(page.getByRole('button',{name:'Manual',exact:true})).toBeDisabled();
  for(const [name,url] of [['Manual Control','/manual-control'],['Mapping & Navigation','/mapping-navigation'],['AI Monitoring','/ai-monitoring'],['Sensors & Telemetry','/sensors-telemetry'],['Settings','/settings']]) {
    await page.getByRole('link',{name,exact:true}).click();await expect(page).toHaveURL(new RegExp(url+'$'));
    if(name==='Manual Control') await expect(page.getByRole('button',{name:'Acquire live manual control'})).toBeDisabled();
    if(name==='Mapping & Navigation') await expect(page.getByRole('button',{name:'Send verified goal',exact:true})).toBeDisabled();
    if(name==='AI Monitoring') await expect(page.getByText('AI inference unavailable', {exact:true})).toBeVisible();
    if(name==='Settings') await expect(page.getByText(/Provider: jetson_ros/)).toBeVisible();
  }
  current={...current,source:'unavailable',telemetry:null,status:{...current.status,state:'OFFLINE',hardwareConnected:false,rosConnected:false},bridge:{...current.bridge,connected:false,error:'Jetson disconnected'}};
  await expect(page.getByRole('alert')).toContainText('Jetson disconnected');
  current=frame();
  await expect(page.getByRole('button',{name:'Manual',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'STOP',exact:true}).click();
  await expect(page.getByRole('alert').filter({hasText:'STOP NOT ACKNOWLEDGED'})).toBeVisible();
  expect(errors).toEqual([]);
});

test('authenticated Live manual uses bounded commands and release revokes the lease', async ({page}) => {
  const current=frame();
  current.control={enabled:true,ready:true,state:'STOPPED',reason:'Offline test fixture only',limits:[.1,.1,.3],requestedStopId:null,outputZeroObserved:false,physicalStopConfirmed:false};
  current.status.controlVerified=true;
  const commands=[], releases=[];
  let disconnect=()=>{}, connections=0;
  await page.route('**/api/robot/telemetry',r=>r.fulfill({json:{...current,timestamp:new Date().toISOString()}}));
  await page.routeWebSocket('**/ws/telemetry',ws=>{
    connections++;
    const timer=setInterval(()=>ws.send(JSON.stringify({...current,timestamp:new Date().toISOString()})),100);
    ws.onClose(()=>clearInterval(timer));
    disconnect=()=>{clearInterval(timer);ws.close();};
  });
  await page.route('**/api/control/session',r=>r.fulfill({json:{authenticated:true,csrf:'test-csrf',expiresIn:300}}));
  await page.route('**/api/control/claim',r=>{
    current.status.ownership='manual';current.control.state='MANUAL';return r.fulfill({json:{acquired:true,source:'manual'}});
  });
  await page.route('**/api/control/heartbeat',r=>r.fulfill({json:{accepted:true}}));
  await page.route('**/api/control/command',r=>{commands.push(r.request().postDataJSON());return r.fulfill({json:{accepted:true}});});
  await page.route('**/api/control/release',r=>{
    releases.push(1);current.status.ownership=null;current.control.state='STOPPED';return r.fulfill({json:{requested:true,acknowledged:false}});
  });
  await page.goto('/manual-control');
  await page.getByRole('combobox',{name:'Data source',exact:true}).selectOption('live');
  const acquire=page.getByRole('button',{name:'Acquire live manual control',exact:true});
  await expect(acquire).toBeDisabled();
  await page.getByLabel('Operator key',{exact:true}).fill('fake-browser-test-key-never-hardware');
  await page.getByRole('button',{name:'Authenticate operator',exact:true}).click();
  await expect(acquire).toBeEnabled();await acquire.click();
  const forward=page.getByRole('button',{name:'Forward (W)',exact:true});
  await expect(forward).toBeEnabled();
  const position=await forward.boundingBox();
  await page.mouse.move(position.x+position.width/2,position.y+position.height/2);
  await page.mouse.down();
  await expect.poll(()=>commands.length).toBeGreaterThan(0);
  await page.mouse.up();
  await expect.poll(()=>releases.length).toBeGreaterThan(0);
  await expect(forward).toBeDisabled();
  expect(commands.every(c=>Math.abs(c.vx)<=.20&&Math.abs(c.vy)<=.15&&Math.abs(c.wz)<=.80)).toBe(true);
  expect(commands.every(c=>Number.isInteger(c.sequence)&&Number.isFinite(c.issuedAtMs))).toBe(true);
  await acquire.click();await expect(forward).toBeEnabled();
  disconnect();
  await expect.poll(()=>releases.length).toBeGreaterThan(1);
  await expect.poll(()=>connections).toBeGreaterThan(1);
  await expect(forward).toBeDisabled();
  await expect(acquire).toBeEnabled();
});
