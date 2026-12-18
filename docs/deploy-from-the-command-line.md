# Deploying from the command line

A Systemcore robot is a git remote. Commit your project with git as you normally would, then push
to the robot to deploy it:

```sh
git add -A
git commit -m "Tune the arm PID"
git push robot
```

The robot checks that the project's entry VI isn't broken, starts it, and keeps the deploy in its
history. Deploys with git, with the `systemcore-deploy` script described below, and from LabVIEW's
**Tools » Systemcore » Deploy** all work the same way and share that history, so a team can mix
them.

## What you need

- The `systemcore-deploy` add-on, which comes in every release archive (see
  [Installing](../README.md#installing)).
- git. On Windows, that's [Git for Windows](https://git-scm.com/download/win).
- A project set up for Systemcore deploys: `systemcore.ini` at the top of the project's git
  repository. Projects made with the **FRC Robot Project** template have it. For another project,
  run `systemcore-deploy init` in its folder.
- The robot set up as a git remote of your copy of the project, once (see
  [Make the robot a git remote](#make-the-robot-a-git-remote)).

## The `systemcore-deploy` script

The add-on's script sets up the remote, and does the few things git can't do on its own: sending
add-ons, listing the robot's deploy history, managing the projects on the robot, and stopping and
starting the robot program. LabVIEW's Deploy runs the same script. It's in the add-on's
`vi.lib/systemcore-deploy` folder:

| Platform | Script |
|---|---|
| Windows | `C:\Program Files\NI\LVAddons\systemcore-deploy\1\vi.lib\systemcore-deploy\systemcore-deploy.cmd` |
| macOS | `/Library/Application Support/National Instruments/LVAddons/systemcore-deploy/1/vi.lib/systemcore-deploy/systemcore-deploy` |
| Linux | `/usr/local/natinst/share/lvaddons/systemcore-deploy/1/vi.lib/systemcore-deploy/systemcore-deploy` |

If you installed the add-ons with `LVAddons.AdditionalLocations`, the script is under that folder
instead. On Windows, `systemcore-deploy.cmd` finds Git for Windows' `sh` and runs the script next
to it. On macOS and Linux, run the script with `sh`.

Give it a short name once, and the rest of this page works as shown:

- **PowerShell** (add to your `$PROFILE`):

  ```powershell
  function systemcore-deploy { & "C:\Program Files\NI\LVAddons\systemcore-deploy\1\vi.lib\systemcore-deploy\systemcore-deploy.cmd" @args }
  ```

- **Git Bash, macOS and Linux** (add to `~/.bashrc` or `~/.zshrc`, with your platform's path):

  ```sh
  alias systemcore-deploy='sh "/c/Program Files/NI/LVAddons/systemcore-deploy/1/vi.lib/systemcore-deploy/systemcore-deploy"'
  ```

Run it in the project's folder, or name the folder with `--project <folder>`. `systemcore-deploy
--help` lists every command and option. Lines that start with `SYSTEMCORE-TOOL:` are written for
LabVIEW's tools, but some carry details for you too, such as the deploy history.

## Make the robot a git remote

`systemcore-deploy init` and `systemcore-deploy clone` do this for you. For a copy of the project
you got another way, such as `git clone` from GitHub, run once:

```sh
systemcore-deploy setup-remote
```

It adds a git remote named `robot` for the robot in the project's settings (see
[Choosing the robot](#choosing-the-robot)), so that:

- `git push robot` deploys the commit you have checked out (`HEAD`), and
- `git fetch robot` gets what the robot runs, as `robot/deploy`, and its deploy log, as
  `robot/log`.

Run it again after the robot's address changes. To work with more than one robot, give each its own
remote: `systemcore-deploy setup-remote practice --target 10.12.34.2` makes `git push practice`
deploy to that one.

What it sets up, in the repository's `.git` folder only:

- The remote `lvdeploy@<robot>:robot.git`, the robot's deploy repository.
- What to fetch and push. The robot has no branches: what it runs is `refs/systemcore/deploy`.
  Only that and `refs/systemcore/log` are fetched, because the robot's other refs hold every
  earlier deploy, including copies of their add-ons.
- SSH settings for the robot, in `.git/systemcore-ssh-config`, which `core.sshCommand` names: the
  key to log in with, and trusting the robot's host key the first time. They apply to the robot
  only; your other remotes keep your own SSH settings. If `core.sshCommand` was already set to
  something else, `setup-remote` leaves it and says so.

## Deploy

```sh
git push robot
```

deploys the commit you have checked out, on whichever branch. The robot's messages come back as
`remote:` lines: it stops the running program, checks the entry VI, and starts it. The last one
says how it went:

| Last robot line | Meaning |
|---|---|
| `SYSTEMCORE: RESULT OK` | The robot runs the new program. |
| `SYSTEMCORE: RESULT WARNING` | Deployed, with a warning, for example the check timed out. |
| `SYSTEMCORE: RESULT BROKEN` | The entry VI is broken. The robot rejected the push, so git reports an error, and the previous program keeps running. The robot's messages list the errors. |
| `SYSTEMCORE: RESULT ERROR` | The robot rejected the push; the lines before say why. |

Before you deploy:

- **Save in LabVIEW.** git deploys what's committed, and unsaved VIs aren't on disk yet. LabVIEW's
  Deploy offers to save them; git can't see them.
- **Commit what you want deployed.** `git push` sends commits only.

`git push robot` sends no add-ons. The robot keeps the ones it has: the robot image's, or those of
an earlier deploy from LabVIEW or with `--addon` (see [Add-ons](#add-ons)).

## When the robot runs something you don't have

If someone else deployed since your last fetch, or the program was edited on the robot, the robot
runs a commit your branch doesn't contain, and git rejects the push as it would on any remote:

```
 ! [rejected]        HEAD -> refs/systemcore/deploy (fetch first)
```

Get the robot's version, put your commits on top of it, then deploy:

```sh
git fetch robot
git rebase robot/deploy
git push robot
```

`git pull --rebase robot refs/systemcore/deploy` does the first two in one step. Rebasing keeps the
history a straight line, without a merge commit each time two people deploy, and the push is then
a plain fast-forward. The robot's commits stay as they are, so its deploy history stays accurate.

Rebase only commits that are on your computer alone. If you've already pushed them somewhere else,
such as your team's GitHub repository, rebasing rewrites them, and that push would then need
`--force`. Merge instead:

```sh
git fetch robot
git merge robot/deploy
git push robot
```

LabVIEW files are binary, so git can't combine two changes to the same VI. When the rebase or merge
stops with conflicts, keep one side:

- **The robot's version:** `git rebase --abort` (or `git merge --abort`), then
  `git reset --hard robot/deploy`. To keep your commits for later, first make a branch of them:
  `git branch my-changes`.
- **Your version:** `git rebase --abort` (or `git merge --abort`), then
  `git push --force-with-lease robot`. The robot's commits stay in its deploy history, so you can
  deploy them again later (see [History and rollback](#history-and-rollback)).

A rebase replays your commits one at a time, so it can stop on a VI that a merge would take as it
is, for example when one of your commits changed it and a later one changed it back. Then
`git rebase --abort` and merge.

`--force-with-lease` replaces only the version you last fetched: if someone deployed again since,
it refuses, so fetch and look first.

Close the project in LabVIEW before changing its files with `git rebase`, `git merge` or
`git reset`, and open it again afterwards.

## Add-ons

A deploy from LabVIEW also sends the add-ons the project uses, such as `wpilib` and `REVlib`, so the
robot runs the same versions as your computer. git can't send them: they aren't part of the project.
After you update the add-ons on your computer, deploy once from LabVIEW, or with the script, naming
each add-on folder:

```powershell
systemcore-deploy deploy --addon "C:\Program Files\NI\LVAddons\wpilib" --addon "C:\Program Files\NI\LVAddons\REVlib"
```

The robot gets the Systemcore build of each add-on's libraries, not your computer's. Unchanged
add-ons aren't sent again, so naming them on every deploy costs little. When the deploy changes the
robot's add-ons, it lists them first, with the robot's version and yours, and says when yours is
older than the robot's.

Your copy of a project opens with your computer's add-ons, not the ones the robot's program was
deployed with, so `systemcore-deploy fetch` and `clone` compare the two (release add-ons carry
their wpilib-labview version in `<add-on>/1/VERSION`): for each add-on, whether yours is the same,
older, newer, other files, or missing. When yours are older or missing, they recommend updating
them first: VIs that use what's newer in the robot's add-ons can show as broken, or work
differently, with older ones. The comparison downloads the robot's add-ons once (later fetches get
only what changed) and looks for yours in the add-ons folder the script is in, or in the folders
named with `--addons-dir`. A robot that uses its image's add-ons (no deploy sent any) isn't
compared.

`systemcore-deploy deploy` is also a one-step deploy: it commits all uncommitted changes first (with
`--message <text>`, or "Deploy to *robot*" as the message), then deploys. When the robot runs
something your branch doesn't have, it stops and lists both sides; `--resolve robot` or `--resolve
mine` then keeps one side as above. `--resolve merge` rebases your commits onto the robot's version
when they're all on your computer alone, and merges otherwise, or when a rebase stops partway.
When the robot already has exactly this deploy, there's nothing to send: if its program was stopped
(with `stop`, or because it failed), `deploy` starts it again.

## History and rollback

```sh
systemcore-deploy history
```

lists every version of the project deployed to the robot, oldest first, on `HISTORY` lines. Each
line has the deploy ID, its result, time, author, commit message, and `in` or `out`: whether the
robot's current deploy contains that version. `CURRENT` names the version the robot runs, and
`LOCAL` the one your checkout is, or is built on. The raw log is in git too, after `git fetch robot`:
`git show robot/log:history.jsonl`.

With a deploy ID:

```sh
systemcore-deploy redeploy 20261127-170115-e01ffdd    # run that version again, with its add-ons
systemcore-deploy checkout 20261127-170115-e01ffdd    # make your branch that version, to edit from there
```

`checkout` commits your uncommitted changes first, and keeps your previous commits under a backup
ref (`refs/systemcore-backup/...`, shown in its output) unless the robot's history already has them.

## Several projects on one robot

A robot keeps every project deployed to it and runs the one deployed last. A project is a git
history, so a project made from the template, or a copy of an example, is a project of its own.

```sh
systemcore-deploy projects                          # list them; * marks the one the robot runs
systemcore-deploy history --robot-project all       # every project's deploys
systemcore-deploy delete-project "Experiments"      # delete one, not the one the robot runs
```

While the robot runs another project, `git push robot` is rejected, because the two histories are
unrelated, and `git merge robot/deploy` refuses for the same reason. `git push --force-with-lease
robot` switches the robot to your project; the other one stays on the robot.

## Choosing the robot

`setup-remote` and the script's commands use the first of these that's set:

1. `--target <address>` on the command line.
2. `[robot] target` in `systemcore.local.ini`: your own setting, which git ignores.
3. `[robot] target` in `systemcore.ini`: the team's setting, committed with the project.

```ini
[robot]
target = SystemCore-1234-FIRST.local
```

An IP address works too. `systemcore-deploy info` shows the project folder, entry VI and robot the
script would use.

## SSH keys

Deploys log in to the robot's `lvdeploy` account over SSH. By default that's with the shared team
key that comes with the add-on, which every robot accepts, or your own keys (your agent and
`~/.ssh`). The team key is public: anyone with the add-on who can reach a robot can deploy to it.

To deploy with a key of your own:

1. **Create a key**, if you don't have one for the robot yet. In PowerShell, Git Bash, macOS or
   Linux:

   ```sh
   ssh-keygen -t ed25519 -f ~/.ssh/robot_key
   ```

   This writes the private key, `robot_key`, and its public half, `robot_key.pub`. (`~` works in
   PowerShell too: Windows' `ssh-keygen` and `scp` expand it.)

2. **Let the robot accept it.** Copy the public half to the robot, and add it there, logging in as
   the robot's `systemcore` user (not `lvdeploy`):

   ```sh
   scp ~/.ssh/robot_key.pub systemcore@<robot>:
   ssh -t systemcore@<robot> sudo lvdeploy add-key robot_key.pub
   ```

   `ssh systemcore@<robot> lvdeploy list-keys` lists the keys the robot accepts.

3. **Use it for this project**, in `systemcore.local.ini`:

   ```ini
   [auth]
   key = C:\Users\me\.ssh\robot_key
   ```

   then run `systemcore-deploy setup-remote` again, so `git push robot` uses it too. LabVIEW's Deploy
   uses it as well.

4. **Check it:** `git fetch robot` should work. Until the robot accepts the key, git fails with
   `Permission denied`, and the script says
   `doesn't accept this SSH key; on the robot run: sudo lvdeploy add-key < key.pub`.

Each developer can use a key of their own this way; the robot accepts any key added to it. For one
command, the script also takes `--key <file>`, or the `SYSTEMCORE_DEPLOY_KEY` environment variable.

5. **Lock the robot to your keys,** once everyone who deploys from a computer has a key added:

   ```sh
   ssh -t systemcore@<robot> sudo lvdeploy remove-team-key
   ```

   The robot then stops accepting the shared team key, also after its software is updated. Deploys
   from the robot's own LabVIEW keep working. Anyone still using the team key gets
   `accepts neither the team key nor your SSH keys`, and needs a key added.
   `sudo lvdeploy allow-team-key` accepts the team key again.

To stop accepting a key, `sudo lvdeploy remove-key <name>`, with the name `lvdeploy list-keys`
shows (or the key's comment). While the team key is off, the robot keeps at least one added key.

If the robot's OS is reinstalled, its host key changes, and SSH refuses to connect. If you expect
that, run `systemcore-deploy setup-remote --trust-new-hostkey`, which forgets the old key.

## Stop, start, and restart the robot program

```sh
systemcore-deploy stop       # stop the robot program
systemcore-deploy start      # start it again
systemcore-deploy restart    # stop it and start it again
```

They control the program the robot already runs; they don't send or change anything. A stopped
program stays stopped until `start`, the next deploy, or a reboot. They find the robot and the SSH
key like the other commands (`--target`, `--key`), and on the robot itself they act on that robot.

The script runs these commands on the robot over SSH with your deploy key, as the deploy account.
Without the script, the same works with `ssh` (it needs the deploy key, as for `git push`), and
`status` shows the deployed program and whether it runs:

```sh
ssh lvdeploy@<robot> stop        # also start, restart and status
```

The robot needs systemcore-labview 0.0.548 or later for these commands.

## Exit codes of the script

| Code | Meaning |
|---|---|
| 0 | Done; for `deploy`, the robot runs the new program, or (`RESULT STARTED`) it already had this deploy and its stopped program was started. |
| 1 | Error; the output says what went wrong. |
| 2 | The robot rejected the deploy because the entry VI is broken; the previous program keeps running. |
| 3 | Deployed with a warning. |
| 4 | Nothing to deploy: the robot already runs this commit. Its program is running, unless the robot can't report its status (systemcore-labview before 0.0.548) or its robot program isn't LabVIEW's; then nothing was started. |
| 10 | A choice is needed: rerun with `--resolve`. |

## How it works

The robot's deploy repository is `lvdeploy@<robot>:robot.git`. A deploy is a push to its
`refs/systemcore/deploy`, and LabVIEW's Deploy and `--addon` also push the add-ons to
`refs/systemcore/addons`. These refs aren't branches, so your repository's branches stay as they
are, and the robot accepts no other refs. While the push is running, the robot checks the entry VI,
starts the program and records the deploy in its history, so the result comes back as the push's
output. The design is in
[ni/systemcore-labview's DEPLOYMENT.md](https://github.com/ni/systemcore-labview/blob/main/docs/DEPLOYMENT.md).
