import { test, expect } from '@playwright/test';

// Fake ROS/HTTP integration only. Account authorization is tested separately
// against isolated PostgreSQL; never connect these fixtures to a robot.
test.beforeEach(async ({ page }) => {
  await page.route('**/api/control/**', route => route.fulfill({status:501,json:{detail:'Unhandled test control request'}}));
  await page.route('**/api/auth/me', route => route.fulfill({json:{id:'test-admin',email:'admin@example.com',full_name:'Hardware Test Admin',role:'ADMIN',permissions:['view_data','operate_robot','edit_settings','manage_users','emergency_stop']}}));
  await page.route('**/api/notifications?*', route => route.fulfill({json:{user_id:'test-admin',items:[],total:0,unread_count:0,as_of:new Date().toISOString()}}));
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
  await page.routeWebSocket('**/ws/telemetry*', socket=>{
    const timer=setInterval(()=>socket.send(JSON.stringify({...current,timestamp:new Date().toISOString()})),400);
    socket.onClose(()=>clearInterval(timer));
  });
  await page.route('**/api/control/stop', route=>route.fulfill({json:{requested:true,acknowledged:false,simulated:false,message:'STOP requested; physical STOP unconfirmed'}}));
  await page.goto('/');
  await expect(page.locator('.metric').filter({hasText:'Speed'})).toContainText('N/A');
  await expect(page.locator('canvas')).toBeVisible();
  await expect(page.getByRole('button',{name:'Manual',exact:true})).toBeEnabled();
  await expect(page.getByRole('button',{name:'Auto',exact:true})).toBeEnabled();
  await page.route('**/api/control/session', route=>route.fulfill({json:{csrf:'test-csrf'}}));
  await page.route('**/api/control/claim', route=>route.fulfill({status:423,json:{detail:'Robot not ready'}}));
  for(const [name,url] of [['Manual Control','/manual-control'],['Mapping & Navigation','/mapping-navigation'],['AI Monitoring','/ai-monitoring'],['Sensors & Telemetry','/sensors-telemetry'],['Settings','/settings']]) {
    await page.getByRole('link',{name,exact:true}).click();await expect(page).toHaveURL(new RegExp(url+'$'));
    if(name==='Manual Control') {
      const acquire=page.getByRole('button',{name:'Acquire live manual control'});
      await expect(acquire).toBeDisabled();
      await page.getByRole('button',{name:'Manual',exact:true}).click();
      await acquire.click();
      await expect(page.getByRole('alert')).toContainText('Robot not ready');
      await expect(page.getByRole('button',{name:'Forward (W)',exact:true})).toBeDisabled();
      await page.getByRole('button',{name:'Auto',exact:true}).click();
    }
    if(name==='Mapping & Navigation') await expect(page.getByRole('button',{name:'Send verified goal',exact:true})).toBeDisabled();
    if(name==='AI Monitoring') await expect(page.getByText('AI inference unavailable', {exact:true})).toBeVisible();
    if(name==='Settings') await expect(page.getByText(/Provider: jetson_ros/)).toBeVisible();
  }
  current={...current,source:'unavailable',telemetry:null,status:{...current.status,state:'OFFLINE',hardwareConnected:false,rosConnected:false},bridge:{...current.bridge,connected:false,error:'Jetson disconnected'}};
  await expect(page.getByRole('alert')).toContainText('Jetson disconnected');
  current=frame();
  await expect(page.getByRole('button',{name:'Manual',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'STOP',exact:true}).click();
  await expect(page.getByRole('alert').filter({hasText:/Physical STOP unconfirmed|STOP NOT ACKNOWLEDGED/i})).toBeVisible();
  expect(errors).toEqual([]);
});

test('authenticated Live manual uses bounded commands and release revokes the lease', async ({page}) => {
  const current=frame();
  current.control={enabled:true,ready:true,state:'STOPPED',reason:'Offline test fixture only',limits:[.1,.1,.3],requestedStopId:null,outputZeroObserved:false,physicalStopConfirmed:false};
  current.status.controlVerified=true;
  const commands=[], releases=[];
  let disconnect=()=>{}, connections=0;
  let rejectHeartbeat=false;
  await page.route('**/api/robot/telemetry',r=>r.fulfill({json:{...current,timestamp:new Date().toISOString()}}));
  await page.routeWebSocket('**/ws/telemetry*',ws=>{
    connections++;
    const timer=setInterval(()=>ws.send(JSON.stringify({...current,timestamp:new Date().toISOString()})),100);
    ws.onClose(()=>clearInterval(timer));
    disconnect=()=>{clearInterval(timer);ws.close();};
  });
  await page.route('**/api/control/session',r=>r.fulfill({json:{authenticated:true,csrf:'test-csrf',expiresIn:300}}));
  await page.route('**/api/control/claim',r=>{
    const {source}=r.request().postDataJSON();
    return new Promise(resolve => setTimeout(resolve, 900)).then(() => {
      current.status.ownership=source;
      current.control.state=source==='manual' ? 'MANUAL' : 'AUTONOMOUS';
      current.telemetry.navigation.goalSubmissionEnabled=source==='autonomous';
      return r.fulfill({json:{acquired:true,source}});
    });
  });
  await page.route('**/api/control/heartbeat',r=>rejectHeartbeat
    ? r.fulfill({status:423,json:{detail:'Control not ready: imu: Stale data'}})
    : r.fulfill({json:{accepted:true}}));
  await page.route('**/api/control/command',r=>{commands.push(r.request().postDataJSON());return r.fulfill({json:{accepted:true}});});
  await page.route('**/api/control/release',r=>{
    releases.push(1);current.status.ownership=null;current.control.state='STOPPED';return r.fulfill({json:{requested:true,acknowledged:false}});
  });
  await page.goto('/manual-control');
  const acquire=page.getByRole('button',{name:'Acquire live manual control',exact:true});
  await expect(page.getByLabel('Operator key',{exact:true})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Authenticate operator',exact:true})).toHaveCount(0);
  await expect(acquire).toBeDisabled();
  await page.getByRole('button',{name:'Manual',exact:true}).click();
  await expect(page).toHaveURL(/\/manual-control$/);
  await expect(page.getByRole('button',{name:'Manual',exact:true})).toHaveAttribute('aria-pressed','true');
  const forward=page.getByRole('button',{name:'Forward (W)',exact:true});
  await expect(forward).toBeDisabled();
  await expect(acquire).toBeEnabled();
  await acquire.click();
  await expect(forward).toBeEnabled();
  await page.getByRole('button',{name:'25%',exact:true}).click();
  await expect(page.locator('#speed')).toHaveValue('25');
  const position=await forward.boundingBox();
  await page.mouse.move(position.x+position.width/2,position.y+position.height/2);
  await page.mouse.down();
  await expect.poll(()=>commands.at(-1)?.vx).toBeCloseTo(.025);
  await page.mouse.up();
  await expect.poll(()=>commands.at(-1)?.vx).toBe(0);
  await expect(forward).toBeEnabled();
  await page.getByRole('button',{name:'Release control',exact:true}).click();
  await expect.poll(()=>releases.length).toBeGreaterThan(0);
  await expect(forward).toBeDisabled();
  expect(commands.every(c=>Math.abs(c.vx)<=.10&&Math.abs(c.vy)<=.10&&Math.abs(c.wz)<=.30)).toBe(true);
  expect(commands.every(c=>Number.isInteger(c.sequence)&&Number.isFinite(c.issuedAtMs))).toBe(true);
  await acquire.click();await expect(forward).toBeEnabled();
  disconnect();
  await expect.poll(()=>releases.length).toBeGreaterThan(1);
  await expect.poll(()=>connections).toBeGreaterThan(1);
  await expect(forward).toBeDisabled();
  await expect(acquire).toBeEnabled();
  await acquire.click();
  await expect(forward).toBeEnabled();
  await page.locator('#speed').fill('75');
  await expect(page.locator('#speed')).toHaveValue('75');
  await forward.focus();
  const previousCommands=commands.length;
  await page.keyboard.down('w');
  await expect.poll(()=>commands.slice(previousCommands).at(-1)?.vx).toBeCloseTo(.075);
  await page.keyboard.up('w');
  await expect.poll(()=>commands.at(-1)?.vx).toBe(0);
  await expect(forward).toBeEnabled();
  rejectHeartbeat=true;
  const alert=page.getByRole('alert').filter({hasText:'imu: Stale data'});
  await expect(alert).toBeVisible();
  await expect(forward).toBeDisabled();
  await expect.poll(()=>releases.length).toBeGreaterThan(2);
  await expect(alert).toBeVisible();
  rejectHeartbeat=false;
  await page.getByRole('button',{name:'Auto',exact:true}).click();
  await expect(page.getByRole('button',{name:'Auto',exact:true})).toHaveAttribute('aria-pressed','true');
  await expect(page).toHaveURL(/\/manual-control$/);
  await expect(forward).toBeDisabled();
  await expect(acquire).toBeDisabled();
  await page.getByRole('link',{name:'Mapping & Navigation',exact:true}).click();
  await expect(page.getByRole('button',{name:'Send verified goal'})).toBeDisabled();
  await page.getByRole('button',{name:'Acquire autonomous control'}).click();
  await expect(page.getByRole('button',{name:'Send verified goal'})).toBeEnabled();
  await page.getByRole('button',{name:'Manual',exact:true}).click();
  await expect(page.getByRole('button',{name:'Manual',exact:true})).toHaveAttribute('aria-pressed','true');
  await expect(page).toHaveURL(/\/mapping-navigation$/);
  await expect(page.getByRole('button',{name:'Send verified goal'})).toBeDisabled();
  await expect(page.locator('section').filter({has:page.getByRole('heading',{name:'Goal (NavigateToPose)',exact:true})}).getByLabel('X (m)',{exact:true})).toBeDisabled();
});

test('live camera streams frames without HTTP image requests or reconnecting on telemetry', async ({page}) => {
  const current=frame();
  current.telemetry.camera={rgb:true,depth:true,fps:null,rgbUrl:'/api/camera/rgb?v=1',depthUrl:'/api/camera/depth?v=1'};
  const jpeg=Buffer.from(await page.evaluate(()=>{
    const c=document.createElement('canvas');c.width=4;c.height=4;
    return c.toDataURL('image/jpeg').split(',')[1];
  }),'base64');
  let requests=0,connections=0,acks=0,paused=false;
  const active = new Set();
  const channels = () => [...active].map(ws => new URL(ws.url()).pathname);
  await page.route('**/api/camera/**',r=>{requests++;return r.fulfill({status:500});});
  await page.route('**/api/robot/telemetry',r=>r.fulfill({json:current}));
  await page.routeWebSocket('**/ws/telemetry*',ws=>{
    let v=0;
    const timer=setInterval(()=>ws.send(JSON.stringify({...current,timestamp:new Date().toISOString(),telemetry:{...current.telemetry,camera:{...current.telemetry.camera,rgbUrl:`/api/camera/rgb?v=${v++}`}}})),100);
    ws.onClose(()=>clearInterval(timer));
  });
  await page.routeWebSocket('**/ws/camera/*',ws=>{
    connections++;
    active.add(ws);
    let timer;
    ws.send(jpeg);
    ws.onMessage(message=>{expect(message).toBe('next');acks++;timer=setTimeout(()=>{if(!paused)ws.send(jpeg);},200);});
    ws.onClose(()=>{clearTimeout(timer);active.delete(ws);});
  });
  await page.goto('/');
  await expect(page.getByAltText('Live rgb camera')).toBeVisible();
  await expect(page.getByAltText('Live depth camera')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'RGB-D',exact:true})).toHaveCount(0);
  await expect.poll(channels).toEqual(['/ws/camera/rgb']);
  await expect.poll(()=>acks).toBeGreaterThan(4);
  await expect(page.locator('.camera-hud')).toContainText(/LIVE · \d+\.\d FPS/);
  await expect(page.getByRole('combobox',{name:'Data source',exact:true})).toHaveCount(0);
  const initialConnections=connections, initialAcks=acks;
  // React StrictMode may open/close an initial development connection.
  await expect.poll(()=>acks).toBeGreaterThan(initialAcks+6);
  expect(connections).toBe(initialConnections);expect(requests).toBe(0);
  await page.getByRole('button',{name:'DEPTH',exact:true}).click();
  await expect(page.getByAltText('Live rgb camera')).toHaveCount(0);
  await expect(page.getByAltText('Live depth camera')).toBeVisible();
  await expect.poll(channels).toEqual(['/ws/camera/depth']);
  await page.setViewportSize({width:1100,height:800});
  await page.getByRole('button',{name:'RGB',exact:true}).click();
  await expect.poll(channels).toEqual(['/ws/camera/rgb']);
  await page.getByRole('button',{name:'DEPTH',exact:true}).click();
  await expect.poll(channels).toEqual(['/ws/camera/depth']);
  await expect(page.getByAltText('Live depth camera')).toBeVisible();
  paused=true;
  await expect(page.getByAltText('Live depth camera')).toHaveCount(0);
  await expect(page.getByText('Waiting for a fresh frame.')).toBeVisible();
});
