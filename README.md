# wpilib-labview

LabVIEW APIs for WPILib and FRC vendor libraries on Systemcore, as LabVIEW add-ons.

| Add-on | What it is |
|---|---|
| [`lvaddons/wpilib`](lvaddons/wpilib) | The LabVIEW WPILib: Systemcore (`MRC`) wrappers, NetworkTables, the WPI robot framework, palettes, the FRC project templates, and the CAN Motor property nodes that REVlib's and CTRELib's motor controllers share (see [CAN Motor property nodes](#can-motor-property-nodes)) |
| [`lvaddons/REVlib`](lvaddons/REVlib) | LabVIEW wrappers for REV Robotics' REVLib (SPARK motor controllers) |
| [`lvaddons/CTRELib`](lvaddons/CTRELib) | LabVIEW wrappers for CTR Electronics' Phoenix 6 (Talon FX and FXS, CANcoder, CANdi, CANdle, CANrange, Pigeon 2): getters, setters, configurators and control requests, and property nodes for the devices |
| [`lvaddons/systemcore-deploy`](lvaddons/systemcore-deploy) | The development-machine side of deploying a LabVIEW project to a Systemcore robot with `git push`, from LabVIEW's Tools menu or [from the command line](docs/deploy-from-the-command-line.md). The robot side is in [ni/systemcore-labview](https://github.com/ni/systemcore-labview). |

## Installing

The [WPILib installer](https://github.com/wpilibsuite/WPILibInstaller-Avalonia) is meant to
install these add-ons along with the rest of WPILib, the way it installs AdvantageScope; until it
does, install them by hand from a release.

Releases track WPILib: `v2027.1-1.0-beta` has the add-ons for WPILib 2027.1-1.0-beta, built
against its libraries, and `v2027.1-1.0-beta.1`, `.2`, ... are later releases built against the
same WPILib. Alpha and beta releases are marked as prereleases. Each release has one
archive per platform, with the same names in every release:

| Platform | Archive |
|---|---|
| Windows x64 | `wpilib-labview-win-x64.zip` |
| Windows arm64 | `wpilib-labview-win-arm64.zip` |
| Linux x64 | `wpilib-labview-linux-x64.zip` |
| Linux arm64 | `wpilib-labview-linux-arm64.zip` |
| macOS (Intel and Apple silicon) | `wpilib-labview-mac-universal.tar.gz` |
| Systemcore | `wpilib-labview-systemcore.zip`, which robots get with [systemcore-labview](https://github.com/ni/systemcore-labview) |

Each archive holds `lvaddons/` (one folder per add-on), the license and third-party notices, and
`VERSION`; each add-on's version folder (`lvaddons/<add-on>/1/`) has the same `VERSION`, which the
deploy tool uses to compare a robot's add-ons with this computer's. To install one, extract it and either:

- copy the folders in its `lvaddons/` into LabVIEW's add-ons folder (`C:\Program Files\NI\LVAddons`
  on Windows, `/Library/Application Support/National Instruments/LVAddons/` on macOS,
  `/usr/local/natinst/share/lvaddons/` on Linux), or
- add the path of its `lvaddons/` folder to `LVAddons.AdditionalLocations` in LabVIEW's
  configuration file (LabVIEW 2024 Q1 and later),

then restart LabVIEW.

`SHA256SUMS` lists every archive's hash, and each file has a `.sigstore.json` file next to it: its
signed build provenance. To check one with the [GitHub CLI](https://cli.github.com/):

```bash
gh attestation verify wpilib-labview-win-x64.zip --repo ni/wpilib-labview \
  --bundle wpilib-labview-win-x64.zip.sigstore.json
```

## Native libraries

The add-ons call two kinds of native libraries, neither of which is committed here:

- **WPILib, REV and CTRE libraries** (`wpiHal`, `ntcoreffi`, `MrcLib`, `REVLibDriver`,
  `CTRE_PhoenixTools`, and others). [`natives.json`](natives.json) pins each one by Maven
  coordinates (or, for CTRE, Python wheel URL), version, and sha256, and
  [`scripts/fetch_natives.py`](scripts/fetch_natives.py) downloads the right ones into each
  add-on's `resource` folder.
- **The shim libraries** `FRC_NetworkTablesLV` and `FRC_CANMotorLV` (wpilib), `FRC_REVLibLV` (REVlib)
  and `FRC_CTRELibLV` (CTRELib), which adapt those libraries to LabVIEW. Their source is in
  [`src/`](src); see [Building](#building). `FRC_CANMotorLV` backs the CAN Motor property nodes (see
  [CAN Motor property nodes](#can-motor-property-nodes)). `FRC_REVLibLV` backs REVlib's property
  nodes and passes on REVlib's calls into REV's C API (see below).
  `FRC_CTRELibLV` backs CTRELib's property nodes (see [CTRE property nodes](#ctre-property-nodes)):
  it loads `CTRE_PhoenixTools` from the add-on and reads and writes Phoenix 6 configs and status
  signals. It also passes on the CTRE calls whose structs hold the CAN bus name
  as a pointer, which a LabVIEW cluster can't: `c_ctre_phoenix6_get_signal` (for every getter VI)
  and `c_ctre_phoenix6_SetUpdateFrequencyForAll`.

Every download, including the headers and libraries the shims build against, is fetched over
HTTPS with certificate verification and checked against its pinned sha256 before it's used; a
mismatch deletes it and stops the build.

To work from a clone, fetch a platform's libraries, then build its shims:

```bash
python scripts/fetch_natives.py --platform windowsx86-64
scripts/build-shims.sh windowsx86-64      # from Git Bash, with Visual Studio 2022 or later
```

To move to a new WPILib release, change `wpilibVersion` in `natives.json` (WPILib's own libraries
use `"version": "wpilib"`); for REV or MrcLib, change their versions. Then run
`python scripts/fetch_natives.py --update-hashes` to record the new hashes. CTRE's Phoenix 6 comes
from its Python wheels (`"wheels"` in `natives.json`): pick the release that WPILib's
[compatibility table](https://github.com/wpilibsuite/SystemcoreTesting/blob/main/CTR-Phoenix.md)
lists for the WPILib release, and change the wheel URLs: Systemcore's from WPILib's 2027 Python
index, the desktop ones from [PyPI](https://pypi.org/project/phoenix6/#files). Then run
`python scripts/ctre_spns.py`, which updates the Phoenix 6 signal numbers `FRC_CTRELibLV` uses
(`--check` reports whether they're current), `python scripts/ctre_properties.py`, which regenerates
CTRELib's property node classes from the new release (CI runs it with `--check`), and
`python scripts/check_ctre_wrappers.py` (needs
`pip install lvkit`), which checks every CTRELib call into CTRE's C API against the new release's
declarations. `python scripts/ctre_test_getters.py` updates which devices each CTRELib getter belongs
to for the tests (run it too after adding or removing a getter); then run `tests/CTRELib/Run CTRELib
Tests.vi` and `tests/CTREProperties/Run CTRE Property Tests.vi` (see [CONTRIBUTING](CONTRIBUTING.md#testing))
against the new release's simulation build.

To release, run the **Build** workflow on `main` with **Release** checked (Actions » Build » Run
workflow). It tags the commit `v<wpilibVersion>`, or `v<wpilibVersion>.<n>` if that WPILib version
has been released before, builds it and publishes the release ([`scripts/version.py`](scripts/version.py)
picks the tag; CI refuses any other). Its **Notes** input adds Markdown to the release's
description, such as add-ons that release doesn't support. Merging to `main` doesn't release anything. Builds between
releases are versioned `<release>-<commits>-g<hash>`, like WPILib's, for example
`2027.1-1.0-beta-1-g4de9574`.

Releases are immutable: once published, a release's files and tag can't change, and its tag can't
be used again, even after the release is deleted. So the workflow uploads every file to a draft
and only then publishes it. If a release goes wrong anyway, release a new commit, which gets the
next number; keep the old tag so `version.py` doesn't pick it again.

Notes:

- On Systemcore, the robot image already provides `wpiutil`, `MrcLib`, and the libraries that `wpiHal`
  and `wpimath` load (`ntcore`, `wpinet`, `datalog`, `telemetry`, `tunables`), so
  `wpilib-labview-systemcore.zip` doesn't include them; the desktop archives do. (`MrcLib`'s Systemcore
  build on Maven is only a stub to link the shims against.)
- The desktop archives also carry the robot's libraries: the wpilib, REVlib and CTRELib add-ons have a
  `1/systemcore/` folder with the libraries and notices `wpilib-labview-systemcore.zip` has in their
  place, and `1/systemcore/desktop-files`, which lists the desktop files they replace. When the
  deploy tool sends an add-on to a robot, it sends those instead of the desktop libraries, so the
  robot gets the add-on exactly as `wpilib-labview-systemcore.zip` has it.
- REVlib's VIs don't call `REVLibDriver` directly: they call functions of the same names and
  prototypes in `FRC_REVLibLV`, which loads REV's libraries from the add-on's folder the first time
  one is called. `REVLibDriver` links against the HAL and the other WPILib libraries in the wpilib
  add-on, and LabVIEW loads a VI's libraries in no fixed order, so VIs calling it directly were
  broken whenever it came first. By the first call, `SPARK Open Brushless.vi` has initialized the
  HAL (`HAL_Init.vi`); a call before that returns REV's `kHALError` (4), and `c REV Lib Error From
  Code.vi` says why. Before `REVLibDriver`, `FRC_REVLibLV` loads `REVLibWpi` and, on desktops,
  `spark_flex_sim` (REV's simulated SPARK firmware, pinned as `REVLib-simlibs`), which REVLib loads
  by name while it runs: Windows doesn't find them in the add-on's folder that way, and REVLib then
  failed with error 1097, or aborted LabVIEW. REV doesn't build `spark_flex_sim` for Linux arm64,
  so on that desktop REVlib's calls return an error. A function `REVLibDriver` doesn't have returns
  `kNotImplemented` (3). [`scripts/rev_wrappers.py`](scripts/rev_wrappers.py) generates the
  forwarding functions from the pinned REV headers; with `--check` (in CI) it also checks that every
  REVlib VI calls REV through `FRC_REVLibLV`.
- The CTRELib VIs call `CTRE_PhoenixTools`, Phoenix 6's C API. Only the robot talks to CAN devices,
  so only it gets CTRE's hardware build. The desktop archives have the simulation build
  (`CTRE_PhoenixTools_Sim`) under that name, with the device simulation libraries it loads, as
  CTRE's Python package uses on a desktop. Those need glibc 2.38 or later on Linux (Ubuntu 24.04, for
  one) and macOS 15 or later.
- A CTRE device's open VI takes the name of its CAN bus. Left empty (the default), Phoenix 6 uses
  the system's default bus, `can_s2` on Systemcore. Systemcore's CAN ports are `can_s0` to `can_s4`,
  a CANivore is named by its name or serial number, and `*` selects any CANivore.

## CAN Motor property nodes

A REV SPARK's and a CTRE Talon FX's or FXS's refnum is also a **CAN Motor** refnum, so code that
takes a CAN Motor (`CANMotorRefnum.ctl`, in the wpilib add-on's `Rock Robotics\WPI\MotorControl\CAN Motor`)
and uses its property nodes works with either vendor's motor. A property node takes its class from
the refnum wired to it: wired to a CAN Motor it lists the properties both vendors' motors have, and
wired to a SPARK or a Talon it also lists that vendor's own.

- The refnums are classes of one generic type, `FRCCANDevice` ("FRC CAN Device"), which the wpilib
  add-on defines (`resource/objmgr/FRCCANDevice.rch`): `CANMotor` (`FRCCANDevice.rc`), the
  properties both vendors' motors support; `RevSpark` (REVlib's `REVSpark.rc`, parent `CANMotor`),
  the rest of a SPARK's; and CTRELib's classes (see [CTRE property nodes](#ctre-property-nodes)), of
  which `CTRE Talon` has parents `CTREPhoenix` and `CANMotor`. A class's own
  properties name its vendor's library and functions; `CANMotor`'s use the type's,
  `FRC_CANMotorLV`.
- LabVIEW calls a property's functions whatever class the refnum is, so `FRC_CANMotorLV` finds the
  vendor: each vendor's open VI registers its session with that vendor's get and set functions
  (`CAN Motor Register.vi`, with `LV_REVSparkMotorOps` or `LV_CTREPhoenixMotorOps`) and its close VI
  removes it (`CAN Motor Unregister.vi`). A refnum that isn't registered reports error 1556.
- A Talon stays a CTRE Talon, and so a CAN Motor, through CTRELib: the Talon open VIs and the Talon
  control requests (`… SetControl.vi`) take and return a CTRE Talon refnum, and the refnum registry
  VIs (`Phoenix6_Device_RefNumRegistrySet.vi` and `…Get.vi`) are polymorphic, with an instance for
  each CTRE class: Set picks the one for the wired refnum, and Get's selector picks what it returns.
  The other CTRELib VIs take any CTRE refnum, a Talon's included.
- A property is a CAN Motor property when it means the same on both vendors and works on both
  simulators: `tests/CANMotor/Run CAN Motor Tests.vi` checks them on a simulated Talon FX and a
  simulated SPARK through a CAN Motor refnum. Where the vendors' units differ, the adapter converts to
  a SPARK's: *Sensor:Encoder:Velocity* is in RPM (a Talon reports rotations per second), and
  *Sensor:Encoder:Position* in rotations on both. The PIDF gains are a SPARK's for a velocity loop
  (kP duty cycle per RPM of error, kI per RPM·ms, kD duty cycle·ms per RPM, kF volts per RPM); a
  Talon's are converted for its duty-cycle control requests, since a slot's gains have the units of
  whichever request uses them. Another vendor's motor joins by defining its class with
  parent `CANMotor` in its own `.rc`, implementing those properties, and registering its sessions.

Property nodes on SPARK and CTRE refnums in code saved with earlier add-ons are broken (their
properties show as invalid), and saving the VI again doesn't fix them. To move such a VI:

1. Replace each broken property node: drop a Property Node (Application Control palette), wire the
   same refnum to it, which gives it the refnum's class, select the same properties, wire them as
   the old node's were, and delete the old node.
2. For CTRE motors, a refnum control, indicator or constant of the CTREPhoenix type
   (`CTREPhoenixRefnum.ctl`) that feeds a motor's property node becomes a CTRE Talon refnum
   (right-click, Replace, Select a Control, `CTRETalonRefnum.ctl` in `CTRE Custom Controls`), or a
   CAN Motor refnum where only the common properties are used. A refnum from `TalonFX_open.vi` or
   `TalonFXS_open.vi` is already a CTRE Talon; pick **CTRE Talon** on
   `Phoenix6_Device_RefNumRegistryGet.vi`'s selector to get one from the registry.

## CTRE property nodes

Each CTRE device's open VI returns its own class, a CTRE Talon (Talon FX and FXS), CTRE CANcoder,
CTRE CANdi, CTRE CANdle, CTRE CANrange or CTRE Pigeon 2 refnum, whose property nodes have every
Phoenix 6 config and status signal of the device, named, typed and documented as CTRE's Phoenix 6
API has them:

- **Configs:**`<group>`**:**`<config>`, such as *Configs:Current Limits:Stator Current Limit*: read
  and write one config, as the device's configurator VI applies them all. A config the opened model
  doesn't have (a Talon FXS's on a Talon FX) reports error 53.
- **Signals:**`<signal>`, such as *Signals:Supply Voltage*, read-only, and the faults under
  *Signals:Faults:* and *Signals:Sticky Faults:*. A property reads the latest value; the getter VIs
  can still wait for a new one and return its timestamps. A few signals have no data until their
  update frequency is set (their help says so), and differential ones need a differential mechanism.
- A position its configurator sets (*Signals:Position* of a Talon or CANcoder, *Signals:Yaw* of a
  Pigeon 2, *Signals:Quadrature Position* of a CANdi) can also be written.

All of them are on their device's class, and those every device has (firmware version, licensing,
the common faults) on `CTREPhoenix`; a Talon also has the CAN Motor properties. Commands stay VIs:
control requests, clearing sticky faults, and applying a whole configuration.
[`scripts/ctre_properties.py`](scripts/ctre_properties.py) generates the classes
(`resource/objmgr/CTREPhoenix.rc`) and the shim's table of them from the pinned phoenix6 wheel; a
property's ID is 0x10000 plus the SPN of its value, so it stays the same from one release to the next.

## Not done yet

- **Examples** for Systemcore are still to be written.
- **A Dashboard project template.**
- **The Swerve subsystem template** is still being brought over.
- **Differential drive** (Arcade and Tank) VIs for Systemcore motor controllers.
- **macOS and Linux desktop** archives are built but untested.

## The bootstrap deploy key

`systemcore-deploy` ships with a default SSH key pair (`vi.lib/systemcore-deploy/team-key/`) so a
team can deploy to a new robot without any setup. The private key is public on purpose. It's a
convenience, not a protection: a team secures its robots by installing its own key and removing
the bootstrap key. See [SECURITY.md](SECURITY.md).

## Building

Builds run in containers wherever the platform allows, the same way in CI and locally, and the
container images are pinned by digest:

- The **shim libraries** for Linux build in WPILib's own build containers
  ([`docker/wpilib-systemcore`](docker/wpilib-systemcore),
  [`docker/wpilib-aarch64`](docker/wpilib-aarch64)) with
  [`scripts/docker-shims.sh`](scripts/docker-shims.sh). Windows (Visual Studio 2022 or later) and
  macOS (Xcode) shims build on those systems with [`scripts/build-shims.sh`](scripts/build-shims.sh).
- The **archives** build in [`docker/Dockerfile`](docker/Dockerfile).

[`scripts/build-in-docker.sh`](scripts/build-in-docker.sh) builds the Linux shims, checks the
repository rules, and builds the archive for every platform, and their `SHA256SUMS`, into
`build/dist/`. Windows and macOS archives include their shims only if `scripts/build-shims.sh` has
built them:

```bash
scripts/build-in-docker.sh
```

[`.github/workflows/build.yml`](.github/workflows/build.yml) builds every platform's shims, then
runs that script, signs the archives on every build except pull requests, and publishes them as
a release when run with **Release** (or for a pushed `v*` tag).

The shims call LabVIEW's C API, declared by the LabVIEW 2026 Q3 `cintools` headers in
[`src/cintools`](src/cintools).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

BSD-3-Clause; see [LICENSE](LICENSE), except the LabVIEW `cintools` headers in
[`src/cintools`](src/cintools), which keep NI's notice. The native libraries in the archives come
with their own licenses; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
