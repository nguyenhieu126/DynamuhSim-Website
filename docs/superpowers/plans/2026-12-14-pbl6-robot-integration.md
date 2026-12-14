# PBL6 Web and Android hardware integration

1. Verify the E08 ROS interface on the Jetson. Check diagnostics, IMU, wheel
   feedback, LiDAR, odometry, map, RGB and depth independently. Defer AI.
2. Extend the FastAPI operator session to native bearer clients alongside
   browser cookie and CSRF authentication. Test claim, heartbeat, bearer
   mismatch and release with a fake Jetson bridge.
3. Add Android Manual controls. Simulate bounded hold-to-drive, release,
   app backgrounding, connection loss and competing clients.
4. Verify the E08 Nav2 action and localization contract. Integrate goal and
   cancellation on web and Android. Test mode transfer, STOP and localization
   loss in simulation before supervised hardware acceptance.

Keep existing watchdogs and readiness checks. Verify the IMU before testing
movement on the robot.

## E08 interface verified from source

Reference: `feat/e08-advanced-slam`, commit `7f66fe0`. The Nav2 launch has
`external_command_owner` to suppress its own motor bridge. With traversability
supervision enabled, its external-owner route must go through
`/traversability/velocity_limit` and Collision Monitor before reaching
`/dynamuhsim/cmd_vel`. Keep autonomous output disabled until the website bridge
and mocked integration test verify this route and single motor-publisher
ownership.
