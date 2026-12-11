// The routes of the frontend and the places a user can search for. Plain data, so scripts read it without Vue,
// router/index.ts gives each route its component.

export interface Entry {
  // Name of the place, like "Vehicle Setup › Configure › Power"
  place: string
  // What the user can find or do there, written for people searching with their own words
  description: string
  // Route to open
  path?: string
  // CSS selector of an app bar button to click instead of opening a route
  button?: string
  // Titles of the tabs to click after navigation
  click_tabs?: readonly string[]
  // CSS selector of the element to highlight
  anchor?: string
}

// A place inside a route, subpath goes after the route path without its parameters
interface Search extends Omit<Entry, 'path' | 'button'> {
  subpath?: string
}

export interface Route {
  path: string
  name: string
  // Routes without search entries, like the extension pages and 404, are left out of the search
  search?: readonly Search[]
}

export const routes = [
  {
    path: '/',
    name: 'Main',
    search: [
      {
        place: 'Main',
        description: 'Home page with the 3D digital twin of the vehicle, system information, ethernet and wifi '
          + 'status and the welcome message.',
      },
    ],
  },
  {
    path: '/vehicle/autopilot',
    name: 'Autopilot',
    search: [
      {
        place: 'Autopilot Firmware',
        description: 'Install or update the flight controller firmware (ArduPilot) for the vehicle type, restore the '
          + 'default firmware, change the board running the autopilot, SITL simulation, serial port configuration, '
          + 'start, stop and restart the autopilot.',
      },
    ],
  },
  {
    path: '/vehicle/setup/:tab?/:subtab?',
    name: 'Vehicle Setup',
    search: [
      {
        place: 'Vehicle Setup',
        description: 'Vehicle and peripherals setup: overview, PWM outputs, sensor calibrations and configuration.',
      },
      {
        place: 'Vehicle Setup › Overview',
        subpath: 'overview',
        description: 'Summary of the vehicle: flight controller, firmware, system ID, frame, onboard computer and '
          + 'sensors, with cards for ping sonar, video, lights, gripper, leak sensors and battery, and a 3D model.',
      },
      {
        place: 'Vehicle Setup › PWM Outputs',
        subpath: 'pwm_outputs',
        description: 'Motor test to spin each motor or thruster and reverse its direction, automatic detection of '
          + 'reversed motors, and the table of flight controller outputs with the servo function of each one (motor, '
          + 'camera mount, camera trigger...) and its PWM value.',
      },
      {
        place: 'Vehicle Setup › Configure',
        subpath: 'configure',
        description: 'Setup tabs: parameters, vehicle body, gyroscope, accelerometer, compass, barometer, lights, '
          + 'failsafes, power, camera gimbal and vehicle ID.',
      },
      {
        place: 'Vehicle Setup › Configure › Parameters',
        subpath: 'configure/parameters',
        description: 'Load the recommended parameter sets for your vehicle and firmware, or reset every parameter to '
          + 'the firmware defaults (wipes the EEPROM), then reboot the autopilot.',
      },
      {
        place: 'Vehicle Setup › Configure › Vehicle Body',
        subpath: 'configure/vehiclebody',
        anchor: '[data-testid="vehicle-body-card"]',
        description: 'Select the vehicle frame and frame subtype and the orientation of the flight controller board '
          + '(AHRS_ORIENTATION).',
      },
      {
        place: 'Vehicle Setup › Configure › Gyroscope',
        subpath: 'configure/gyroscope',
        description: 'Calibrate the gyroscopes with the vehicle standing still, see angular speed and offsets per '
          + 'axis and calibrate them automatically at startup.',
      },
      {
        place: 'Vehicle Setup › Configure › Accelerometer',
        subpath: 'configure/accelerometer',
        anchor: '[data-testid="accelerometer-calibration"]',
        description: 'Accelerometer calibration: full calibration on every side of the vehicle, quick calibration on '
          + 'a level surface and level horizon to trim pitch and roll when the vehicle floats tilted.',
      },
      {
        place: 'Vehicle Setup › Configure › Compass',
        subpath: 'configure/compass',
        description: 'Compass (magnetometer) calibration: full onboard calibration by spinning the vehicle, quick '
          + 'calibration for large vehicles, compass learn, magnetic declination and the compass priority order.',
      },
      {
        place: 'Vehicle Setup › Configure › Baro',
        subpath: 'configure/baro',
        anchor: '[data-testid="baro-calibrate-button"]',
        description: 'Calibrate the barometers (pressure sensors) so depth or altitude reads zero at the surface.',
      },
      {
        place: 'Vehicle Setup › Configure › Lights',
        subpath: 'configure/lights',
        anchor: '[data-testid="lights-config-card"]',
        description: 'Lights setup: output pin of lights 1 and 2 and how many joystick button presses go from 0 to '
          + '100% brightness.',
      },
      {
        place: 'Vehicle Setup › Configure › Failsafes',
        subpath: 'configure/failsafes',
        description: 'What the vehicle does when something goes wrong: lost connection with the ground station '
          + '(heartbeat), no pilot input, leak, low battery voltage, internal pressure, internal temperature, EKF '
          + 'variance and crash detection.',
      },
      {
        place: 'Vehicle Setup › Configure › Power',
        subpath: 'configure/power',
        anchor: '[data-testid="power-battery-card"]',
        description: 'Battery and power monitor: pick the power module (Power Sense Module, Navigator, 3DR Iris), '
          + 'voltage and current pins, voltage multiplier and amps per volt calibration, battery capacity and '
          + 'minimum arming voltage for battery 1 and 2.',
      },
      {
        place: 'Vehicle Setup › Configure › Camera Gimbal',
        subpath: 'configure/camera',
        anchor: '[data-testid="camera-gimbal-card"]',
        description: 'Camera mount and gimbal servo setup: minimum and maximum PWM and angle of the tilt servo, '
          + 'reverse direction, stabilize, and zoom and focus speed of servo cameras.',
      },
      {
        place: 'Vehicle Setup › Configure › Vehicle ID',
        subpath: 'configure/systemid',
        description: 'MAVLink system ID of the vehicle (MAV_SYSID). The BlueOS core container must restart for a '
          + 'change to take place.',
      },
    ],
  },
  {
    path: '/vehicle/pings',
    name: 'Pings',
    search: [
      {
        place: 'Ping Sonar Devices',
        description: 'Manage Ping sonar devices (Ping1D echosounder, Ping360 scanning sonar): model, revision, IP '
          + 'bridge, MAVLink distance sensor messages for the autopilot and serial ports to ignore.',
      },
    ],
  },
  {
    path: '/vehicle/logs',
    name: 'Log Browser',
    search: [
      {
        place: 'Log Browser',
        anchor: '[data-testid="log-manager"]',
        description: 'Browse, download and delete the autopilot logs of the vehicle: telemetry (.tlog) and binary '
          + '(.bin) flight logs.',
      },
    ],
  },
  {
    path: '/vehicle/endpoints',
    name: 'Endpoints',
    search: [
      {
        place: 'MAVLink Endpoints',
        anchor: '[data-testid="endpoints-manager"]',
        description: 'Create, edit and delete the MAVLink endpoints (UDP, TCP or serial) that ground control '
          + 'stations and other systems connect to, choose the MAVLink router and when telemetry logs are recorded.',
      },
    ],
  },
  {
    path: '/tools/file-browser/:path*',
    name: 'File Browser',
    search: [
      {
        place: 'File Browser',
        description: 'Browse, upload, download and delete the files of the onboard computer, for example to fetch '
          + 'logs or edit configuration files.',
      },
    ],
  },
  {
    path: '/tools/disk',
    name: 'Disk',
    search: [
      {
        place: 'Disk',
        description: 'Visualize what is using the disk space and delete files and folders.',
      },
    ],
  },
  {
    path: '/tools/web-terminal',
    name: 'Terminal',
    search: [
      {
        place: 'Terminal',
        description: 'Web based terminal (console, shell) on the onboard computer, for debugging and development.',
      },
    ],
  },
  {
    path: '/tools/version-chooser',
    name: 'Version Chooser',
    search: [
      {
        place: 'BlueOS Version',
        description: 'Current BlueOS version, update to the latest, switch to another version, local and remote '
          + 'versions, delete old versions, upload a version file (.tar) by hand, log in to Docker Hub, release '
          + 'notes and bootstrap update. Pirate mode shows every version.',
      },
    ],
  },
  {
    path: '/vehicle/video-manager',
    name: 'Video Manager',
    search: [
      {
        place: 'Video Streams',
        anchor: '[data-testid="video-manager"]',
        description: 'Video manager: cameras and video devices, create and edit video streams (RTSP, UDP, H264, '
          + 'MJPEG), camera controls, thumbnails and previews, redirect sources, Raspberry Pi legacy camera support '
          + 'and the SDP file of a stream.',
      },
    ],
  },
  {
    path: '/tools/bridges',
    name: 'Bridges',
    search: [
      {
        place: 'Serial Bridges',
        anchor: '[data-testid="serial-bridges"]',
        description: 'Create UDP or TCP to serial bridges to reach a serial device (radio, sensor, other board) '
          + 'connected to the onboard computer from another computer, in server or client mode with a baudrate.',
      },
    ],
  },
  {
    path: '/tools/nmea-injector',
    name: 'NMEA Injector',
    search: [
      {
        place: 'NMEA Injector',
        anchor: '[data-testid="nmea-injector"]',
        description: 'Receive NMEA sentences (GPS, GPGNSS) over UDP or TCP and send them to the autopilot as MAVLink '
          + 'GPS input, each socket with its own MAVLink component ID.',
      },
    ],
  },
  {
    path: '/tools/available-services',
    name: 'Available Services',
    search: [
      {
        place: 'Available Services',
        description: 'Every service running in BlueOS that serves a web page, with its port, name, web page, API '
          + 'documentation and versions.',
      },
    ],
  },
  {
    path: '/tools/system-information',
    name: 'System Information',
    search: [
      {
        place: 'System Information',
        description: 'System monitor of the onboard computer: CPU, memory, disk and ethernet status, with tabs for '
          + 'processes, network, USB, kernel, journal, firmware and about.',
      },
      {
        place: 'System Information › Processes',
        click_tabs: ['Processes'],
        anchor: '[data-testid="system-processes"]',
        description: 'Running processes with PID, CPU and memory use, status, command, working directory and '
          + 'environment.',
      },
      {
        place: 'System Information › Network',
        click_tabs: ['Network'],
        anchor: '[data-testid="system-network-card"]',
        description: 'Network interfaces of the onboard computer with MAC address and packets and bytes received and '
          + 'transmitted.',
      },
      {
        place: 'System Information › USB',
        click_tabs: ['USB'],
        anchor: '[data-testid="system-usb"]',
        description: 'USB buses and the devices connected to the onboard computer.',
      },
      {
        place: 'System Information › Kernel',
        click_tabs: ['Kernel'],
        description: 'Live kernel log messages of the onboard computer. Only shown in pirate mode.',
      },
      {
        place: 'System Information › Journal',
        click_tabs: ['Journal'],
        description: 'Live system journal (systemd) logs of the onboard computer. Only shown in pirate mode.',
      },
      {
        place: 'System Information › Firmware',
        click_tabs: ['Firmware'],
        anchor: '[data-testid="system-firmware"]',
        description: 'Raspberry Pi firmware and bootloader versions and the USB controller (VL085) firmware, with '
          + 'update buttons. Only shown in pirate mode.',
      },
      {
        place: 'System Information › About',
        click_tabs: ['About'],
        description: 'Operating system, kernel, hardware model, hostname and time of the onboard computer.',
      },
    ],
  },
  {
    path: '/tools/mavlink-inspector',
    name: 'Mavlink Inspector',
    search: [
      {
        place: 'MAVLink Inspector',
        description: 'Inspect the live MAVLink messages and fields coming from the vehicle.',
      },
    ],
  },
  {
    path: '/tools/network-test',
    name: 'Network Test',
    search: [
      {
        place: 'Network Test',
        description: 'Test the speed of the network link between the topside computer and the vehicle, and the '
          + 'internet connection of the vehicle.',
      },
      {
        place: 'Network Test › Local network test',
        click_tabs: ['Local network test'],
        anchor: '[data-testid="local-network-test"]',
        description: 'Download speed, upload speed and latency between the topside computer and the vehicle.',
      },
      {
        place: 'Network Test › Internet speed test',
        click_tabs: ['Internet speed test'],
        anchor: '[data-testid="internet-speed-test"]',
        description: 'Download speed, upload speed and latency of the vehicle internet connection, with the test '
          + 'server and provider.',
      },
    ],
  },
  {
    path: '/tools/bag-editor',
    name: 'Bag editor',
    search: [
      {
        place: 'Bag Editor',
        description: 'Edit the settings stored by the Bag of Holding service as JSON.',
      },
    ],
  },
  {
    path: '/extensions/:port',
    name: 'Extensions',
  },
  {
    path: '/extension/:name/*',
    name: 'Named Extensions (wildcard)',
  },
  {
    path: '/extension/:name',
    name: 'Named Extensions',
  },
  {
    path: '/extensionv2/:name',
    name: 'Named Extensions (v2)',
  },
  {
    path: '/tools/extensions-manager',
    name: 'Extension Manager',
    search: [
      {
        place: 'Extensions',
        description: 'Install and manage BlueOS extensions (Docker containers): installed extensions, the extension '
          + 'store, install from a .tar file, create from scratch, update, uninstall, logs, permissions and manifest '
          + 'sources.',
      },
    ],
  },
  {
    path: '/vehicle/parameters',
    name: 'Parameter Editor',
    search: [
      {
        place: 'Autopilot Parameters',
        anchor: '[data-testid="parameters-table"]',
        description: 'Table with every autopilot parameter, its description, range and value. Search, edit and save '
          + 'a parameter, load a parameter file, reboot the autopilot so a change takes effect.',
      },
    ],
  },
  {
    path: '/settings',
    name: 'Settings',
    search: [
      {
        place: 'Settings',
        description: 'BlueOS preferences: dark or light theme, language, pirate (advanced) mode, developer mode, '
          + 'download or clear system and MAVLink logs, run the setup wizard again and reset all settings.',
      },
      {
        place: 'Wizard',
        anchor: '[data-testid="settings-run-wizard"]',
        description: 'Setup wizard for the first configuration: check internet, choose the vehicle (ROV, boat or '
          + 'other), vehicle name and hostname, vehicle image, firmware install and wifi hotspot. Run it again from '
          + 'the settings.',
      },
    ],
  },
  {
    path: '*',
    name: '404',
  },
] as const satisfies readonly Route[]

export type RouteName = typeof routes[number]['name']

// App bar menus and tray icons, opened by clicking their button when they have one
const app_locations: Entry[] = [
  {
    place: 'Wifi Tray Menu',
    button: '#wifi-tray-menu-button',
    anchor: '[data-testid="wifi-manager"]',
    description: 'Wifi: scan and connect to wifi networks, disconnect, forget a network, turn the hotspot on or off, '
      + 'hotspot QR code, hotspot name and password and the smart hotspot.',
  },
  {
    place: 'Ethernet Tray Menu',
    button: '#ethernet-tray-menu-button',
    anchor: '[data-testid="ethernet-manager"]',
    description: 'Ethernet interfaces: add a static IP address, ask for a dynamic IP (DHCP) and enable or disable a '
      + 'DHCP server on an interface.',
  },
  {
    place: 'Internet Tray Menu',
    button: '#internet-tray-menu-button',
    description: 'Internet connection of the vehicle, with the network interface priority and the DNS configuration.',
  },
  {
    place: 'Internet Tray Menu › Network Interface Priority',
    button: '#internet-tray-menu-button',
    click_tabs: ['Network Interface Priority'],
    anchor: '[data-testid="network-interface-priority"]',
    description: 'Drag the network interfaces to choose which one the vehicle uses first to reach the internet. '
      + 'Applying needs a system reboot.',
  },
  {
    place: 'Internet Tray Menu › Dns Configuration',
    button: '#internet-tray-menu-button',
    click_tabs: ['Dns Configuration'],
    anchor: '[data-testid="dns-configuration"]',
    description: 'Host DNS nameservers: add or remove a nameserver and lock the DNS configuration so other services '
      + 'cannot change it.',
  },
  {
    place: 'Cloud Tray Menu',
    button: '#cloud-tray-menu-button',
    description: 'BlueOS Cloud: connect the vehicle to the cloud with a token and install the Major Tom extension.',
  },
  {
    place: 'Notifications Tray Menu',
    button: '#notifications-tray-menu-button',
    description: 'Notifications and warnings from BlueOS services, the event log, follow logs, show old messages and '
      + 'group by service.',
  },
  {
    place: 'Beacon Tray Menu',
    button: '#beacon-tray-menu-button',
    description: 'Warning shown when BlueOS is reached through its wifi hotspot while a wired connection is '
      + 'available, with a link to the .local address of the wired connection.',
  },
  {
    place: 'Health Tray Menu',
    button: '#health-tray-menu-button',
    description: 'Health of the onboard computer: core temperature, voltage, current and the high disk usage '
      + 'warning.',
  },
  {
    place: 'Gps Tray Menu',
    button: '#gps-tray-menu-button-1',
    description: 'GPS status: position coordinates, altitude, satellites in view, connection type, horizontal and '
      + 'vertical accuracy and yaw. Warns when the autopilot has no valid position estimate.',
  },
  {
    // Clicking it switches the theme, so it is only highlighted
    place: 'Theme Tray Menu',
    anchor: '#theme-tray-menu-button',
    description: 'Switch between the dark and the light theme.',
  },
  {
    place: 'System Checker Tray Menu',
    button: '#system-checker-tray-menu-button',
    description: 'Problems found by the system checker in the vehicle configuration.',
  },
  {
    place: 'Vehicle Reboot Required Tray Menu',
    button: '#vehicle-reboot-required-tray-menu-button',
    description: 'Shown when the autopilot must be rebooted for new settings to take effect, with a reboot button.',
  },
  {
    place: 'On Board Computer Required Tray Menu',
    button: '#on-board-computer-required-tray-menu-button',
    description: 'Shown when the onboard computer must be rebooted for changes to take effect.',
  },
  {
    place: 'Pirate Mode Tray Menu',
    button: '#pirate-mode-tray-menu-button',
    description: 'Turn pirate mode (advanced mode) on or off to show hidden pages and advanced settings.',
  },
  {
    place: 'Vehicle Banner',
    anchor: '#vehicle-banner',
    description: 'Vehicle name, mDNS hostname and picture at the top of the menu: edit the vehicle details and pick '
      + 'or upload an image.',
  },
  {
    place: 'Power Menu',
    button: '#power-menu-button',
    description: 'Restart the autopilot, soft restart the BlueOS core container, reboot or power off the onboard '
      + 'computer.',
  },
  {
    place: 'Settings Menu',
    button: '#settings-menu-button',
    description: 'Button that opens the Settings page.',
  },
  {
    place: 'Report Menu',
    button: '#feature-request-button',
    description: 'Send feedback: report a bug or request a feature on GitHub or with a simple report, and discuss '
      + 'ideas on the forum.',
  },
]

// '/vehicle/setup/:tab?/:subtab?' becomes '/vehicle/setup'
function basePath(path: string): string {
  return path.replace(/\/:.*$/, '')
}

export const locations: Entry[] = [
  ...routes.flatMap((route: Route) => (route.search ?? []).map(({ subpath, ...entry }) => ({
    ...entry,
    path: subpath ? `${basePath(route.path)}/${subpath}` : basePath(route.path),
  }))),
  ...app_locations,
]
