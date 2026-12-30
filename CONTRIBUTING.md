# Contributing to wpilib-labview

Contributions to wpilib-labview are welcome from all!

wpilib-labview is managed via [git](https://git-scm.com), with the canonical upstream
repository hosted on [GitHub](https://github.com/ni/wpilib-labview/).

wpilib-labview follows a pull-request model for development.  If you wish to
contribute, you will need to create a GitHub account, fork this project, push a
branch with your changes to your project, and then submit a pull request.

Please remember to sign off your commits (e.g., by using `git commit -s` if you
are using the command line client). This amends your git commit message with a line
of the form `Signed-off-by: Name Lastname <name.lastmail@emailaddress.com>`.
Please include all authors of any given commit into the commit message with
a `Signed-off-by` line. This indicates that you have read and signed the Developer
Certificate of Origin (see below) and are able to legally submit your code to
this repository.

See [GitHub's official documentation](https://help.github.com/articles/using-pull-requests/) for more details.

# Getting Started

- You need LabVIEW 2025 or later (see `MinimumSupportedLVVersion` in each add-on's
  `lvaddoninfo.json`) and Python 3.
- Fetch the native libraries for your platform and build its shim libraries:
  `python scripts/fetch_natives.py --platform windowsx86-64`, then
  `scripts/build-shims.sh windowsx86-64` from Git Bash with Visual Studio 2022 or later (see
  [README.md](README.md#native-libraries)).
- Point LabVIEW at the repository's add-ons by adding its `lvaddons` folder to
  `LVAddons.AdditionalLocations` in LabVIEW's configuration file (`LabVIEW.ini` on Windows,
  `labview.conf` on Linux), then restart LabVIEW.
- Don't commit per-machine files (`*.aliases`, `*.lvlps`, `*.UserState/`); `.gitignore` already
  excludes them.

# Saving LabVIEW files

Each pull request's VI review checks the VIs and controls it adds or changes against these rules.

- Save them in the oldest supported LabVIEW version. Separate each one's compiled code from its source
  (VI Properties » General); LabVIEW then saves the files under `lvaddons` in the version
  `lvaddons/.lvversion` names, whichever LabVIEW you save them with.
- Edit an add-on's files where LabVIEW loads the add-on from (the repository's `lvaddons`, set up as
  above), so they link each other through `<vilib>` rather than by an absolute path only your machine has.
- When you change a subVI's connector pane, check the VIs that call it still wire it as meant.

# Testing

- `scripts/build-in-docker.sh` builds the Linux shim libraries in WPILib's containers and the
  archives in the same container CI uses (it needs Docker and a POSIX shell, such as Git Bash on
  Windows). It also runs `scripts/check_repo.py`, which checks the repository rules CI enforces.
- The shim libraries in `src/` have no automated tests; exercise changes to them on a Systemcore
  robot, and check that each library exports what its `.exports` file lists.
- `scripts/check_ctre_wrappers.py` (CI runs it before building; needs `pip install lvkit`) reads
  every Call Library Function Node in CTRELib with lvkit and checks it against CTRE's declaration of
  the function in the pinned phoenix6 wheel, or for `FRC_CTRELibLV` against the functions its C++
  source defines: library, convention, and each parameter's type and how it's passed, a cluster
  member by member. A call that doesn't match can hang LabVIEW or corrupt its memory. Parameters
  that point at pointers, or pass an address the VI got elsewhere, aren't checked; run those calls
  against CTRE's simulation build, which the Windows archive ships. It also checks the CTRE
  functions the shim's C++ looks up, as its typedefs and structures declare them, against the wheel,
  so a Phoenix 6 upgrade that changes one fails.
- `tests/CTRELib/Run CTRELib Tests.vi` runs CTRELib against CTRE's simulated devices in LabVIEW on
  Windows x64, where the add-on ships the simulation build of `CTRE_PhoenixTools` (point LabVIEW at
  this repository's `lvaddons`, with the native libraries fetched and the shims built, see Getting
  Started). It runs `Test <device>.vi` for the Talon FX, Talon FXS, CANcoder, CANdi, CANdle,
  CANrange and Pigeon 2 one after another (about a minute and a half), each of which simulates the
  device, opens it and sets the simulation's inputs, then checks that the getters read back what was
  simulated, sets and reads back a position and sets the same one again, applies the device's
  default configuration, and for the Talons sends control requests and checks the simulated motor
  voltage and control mode. Each also runs `helpers/Test Getters.vi`, which calls every getter of
  the device that `tests/CTRELib/getters.csv` lists through VI Server and checks it returns without
  error. `python scripts/ctre_test_getters.py` writes `getters.csv` from the getter VIs and the
  pinned phoenix6 wheel (CI runs it with `--check`), so adding or removing a getter, or a Phoenix 6
  release that moves a signal, needs only that, not changes to the test VIs. A Talon's differential
  and averaged signals report CTRE's RX timeout (-1003) without a differential mechanism, which
  `getters.csv` allows. Last, `Test TalonFX.vi` runs `helpers/Test Properties.vi`, which checks the
  CTRE Talon property nodes on the device's refnum: a status signal and a config read, configs
  written and read back, the cluster properties (whose types are the CAN Motor typedefs in the
  wpilib add-on), and one of the Talon's own properties. It puts back the configs it writes, because CTRE's
  simulator keeps each device's configs between runs
  (in `ctre_sim` in LabVIEW's folder; delete a device's file there to start it from its defaults).
  `passed` says whether every check passed; `failures` lists the ones that didn't, `results` all of
  them. Run it from a fresh LabVIEW: a VI that hangs in CTRE's library can only be stopped by
  quitting LabVIEW, and a second run in the same LabVIEW can fail. The tests aren't part of the
  add-ons.
- `tests/CANMotor/Run CAN Motor Tests.vi` runs the same CAN Motor property node checks
  (`helpers/Test CAN Motor.vi`, given only a CAN Motor refnum) on a simulated Talon FX and a
  simulated SPARK, which REV's simulator only reports signals for while it's iterated, as a robot
  program's loop does. The Talon FX's refnum first goes through a control request and the CTRE refnum
  registry, which return it as a CTRE Talon. Set up LabVIEW as for the CTRELib tests, with REVlib from this repository too,
  and run it from a fresh LabVIEW. A property belongs to CAN Motor (`FRCCANDevice.rc`) when it means
  the same on both vendors and passes there; see [CAN Motor property nodes](README.md#can-motor-property-nodes).
- `tests/CTREProperties/Run CTRE Property Tests.vi` checks every CTRELib property node of each
  simulated CTRE device (`Test <device> Properties.vi`, with the checks in `helpers/<device> <n>.vi`):
  each config is read, written with another value, read back and put back; each status signal is
  read; and a property the device's model doesn't have (a Talon FXS config on a Talon FX) must report
  error 53. Each device gets its own ID: CTRE's simulated devices keep running after they're
  closed, and a Talon FXS with the ID of the Talon FX before it doesn't answer config requests. The
  Talon FXS test sets its external sensor's simulation inputs and the update frequency of the
  signals that have none by default, as `Test TalonFXS.vi` does. Differential signals may report
  CTRE's RX timeout (-1003) without a differential mechanism, and the simulated Talon FXS doesn't have
  the Quadrature Edges Per Rotation and Absolute Sensor Discontinuity Point configs (error 53). The
  VIs were generated from the same model as `CTREPhoenix.rc` ([`scripts/ctre_properties.py`](scripts/ctre_properties.py)),
  so they check this Phoenix 6 release's properties; properties a later release adds aren't checked
  until checks for them are added. Run it from a fresh LabVIEW, set up as for the CTRELib tests.
- A test VI's property reads have to use their values: LabVIEW doesn't run a property read whose
  value nothing uses, so its check would pass without reading anything.
- Test changes to the APIs on a Systemcore robot with a project created from the
  FRC robot project template.

# Reviewing VI changes

GitHub can't show what changed in a VI, so each pull request that changes LabVIEW files gets a VI review:
before and after views of its VIs and controls (block diagram, front panel, connector pane and properties),
made by [lvkit](https://github.com/pragmatest-dev/lvkit) without LabVIEW and published on the repository's
GitHub Pages site, for the whole pull request and for each of its commits against its parent. A comment on
the pull request and its "VI review" status link to it.

- In a VI's view, select a change, choose **Copy link to change N** and paste the link in a comment on the
  file in **Files changed**, or on the commit in a commit's review.
- lvkit can miss changes (some data type changes, for one), so "no differences found" doesn't mean a file is
  the same. Open a VI in LabVIEW when it matters.
- The review also checks each added or changed VI and control against [the rules for saving
  them](#saving-labview-files) and lists what doesn't follow them in its table and comment.
- **Copilot's notes (advisory)** in the comment come from `scripts/vi_ai_review.py`: Copilot reads lvkit's
  Python translation of the changed VIs, with the pull request's description and how the C libraries declare
  the functions a VI calls, and points out what may be bugs; then it reads them all together for problems
  that span VIs, such as siblings wired differently. lvkit translates every changed VI (up to 1000), and the
  VIs whose changes have the same shape (the same lines changed in the same structure, whatever they call)
  are grouped: Copilot reads one VI of each group, added VIs' groups first, then the largest, and the comment
  says which VIs each one stands for. It can be wrong and miss things, so check a note in the VI before
  acting on it. Each VI it reads is one Copilot request, billed to the organization; the repository variable
  `VI_REVIEW_COPILOT_MAX_VIS` changes how many it reads (30), and `VI_REVIEW_COPILOT=off` turns the notes off.
- The **VI Review** workflow (`.github/workflows/vi-review.yml`) runs for the pull request and triggers
  **VI Review Publish** (`vi-review-publish.yml`), which runs `scripts/vi_review.py` from main. To review a
  pull request again, run VI Review Publish from the Actions tab with its number. Reviews stay for 30 days.
- To look at a review before it's published, run lvkit yourself: `pip install lvkit`, then
  `lvkit diff before.vi after.vi --open`. VI Review Publish installs lvkit with the fixes in
  `scripts/lvkit-patches` (each says what it fixes) through `scripts/install-lvkit.sh`; to see what it would
  show, install it the same way: `LVKIT_VERSION=<its version> sh scripts/install-lvkit.sh`.

# Developer Certificate of Origin (DCO)

   Developer's Certificate of Origin 1.1

   By making a contribution to this project, I certify that:

   (a) The contribution was created in whole or in part by me and I
       have the right to submit it under the open source license
       indicated in the file; or

   (b) The contribution is based upon previous work that, to the best
       of my knowledge, is covered under an appropriate open source
       license and I have the right under that license to submit that
       work with modifications, whether created in whole or in part
       by me, under the same open source license (unless I am
       permitted to submit under a different license), as indicated
       in the file; or

   (c) The contribution was provided directly to me by some other
       person who certified (a), (b) or (c) and I have not modified
       it.

   (d) I understand and agree that this project and the contribution
       are public and that a record of the contribution (including all
       personal information I submit with it, including my sign-off) is
       maintained indefinitely and may be redistributed consistent with
       this project or the open source license(s) involved.

(taken from [developercertificate.org](https://developercertificate.org/))

See [LICENSE](https://github.com/ni/wpilib-labview/blob/main/LICENSE)
for details about how wpilib-labview is licensed.
