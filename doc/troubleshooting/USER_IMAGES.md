# Troubleshooting: User images

Open Linux images of the users: follow an experiment with an image, why a
node booted its default image, the image cache.

Part of the [troubleshooting guide](../TROUBLESHOOTING.md), which has the
address plan of a site used in the examples. How it works:
[OPEN_LINUX_ROOTFS.md](../OPEN_LINUX_ROOTFS.md), User images.

## The chain

1. Submission (`iotlab-experiment submit -l <site>,<archi>,<ids>,image=<reference>`
   or the web portal): the experiment carries `associations.image`.
2. Testbed manager: sends `imageassociations` to the site manager of each
   site, with the nodes of the site.
3. Site manager: before the Linux distribution setup, `user-image pull
   <user> <exp_id> <flavour> <reference>` on the site host (forced command
   `iotlab-site-command`), once per image and flavour.
4. Site host, `iotlab-user-image`: size in the registry, pull, checks,
   unpack in `/iotlab/data/user-images/<user>/<exp_id>/<flavour>/<version>/`.
5. nfs container, `start.py`: the image is the lower layer of the root
   filesystem of the nodes; `stop.py` removes it at the end.

Any failure on the way: the node boots its default image, the experiment
goes on.

## A site ready for user images

On the site host:

```bash
cat /etc/iotlab/user-image.json                                  # registries, sizes, flavours
grep -c 'command="/usr/local/bin/iotlab-site-command"' /root/.ssh/authorized_keys   # 1
iptables -S INPUT | grep 2222                                    # a -s <site manager> rule
docker exec site-manager env | grep -E 'USER_IMAGE_FLAVOURS|HOST_POWER'
docker exec site-manager python3 -c "import socket; socket.create_connection(('192.168.1.223', 2222), 5); print('ok')"
docker exec nfs ls -d /iotlab/user-images                        # mounted in the nfs container
crontab -l | grep "iotlab-user-image gc"
cat /iotlab/data/oci/open/<flavour>/<tag>/.base-version         # base version of the deployed images
```

Expected: `USER_IMAGE_FLAVOURS` lists the archis of the site
(`a8:debian-armhf,jetson-nano:jetson-nano,...`), `ok` for the connection.
Without the firewall rule the pull waits for the connection timeout, then
the default image (`configure_iptables`).

## Follow an experiment

The experiment as submitted (workstation):

```bash
iotlab-experiment get -i <exp id> -p | grep -A6 associations
```

On the site host, during the start:

```bash
journalctl -t site-manager -t iotlab-user-image -t nfsd -f | grep -E "exp=<exp id>|<exp id> pull|pulled|unpacked|User image|user image|start_stop"
```

Expected, in order:

| Log | Line |
|-----|------|
| `iotlab-user-image` | `<user>: <exp id> pull <reference> (<platform>, <N> bytes)` |
| `iotlab-user-image` | `<user>: <reference> pulled in <N>s` (a few seconds when its layers are in the cache) |
| `iotlab-user-image` | `<user>: <reference> unpacked: /iotlab/data/user-images/<user>/<exp id>/<flavour>/<version>` |
| site manager | `User image <reference> (<flavour>) for <N> node(s) in <N>s: /iotlab/user-images/...` |
| site manager | `user images done in <N>s` |
| nfsd | `Start experiment: <user>-<exp id>_<n> /iotlab/user-images/...`, then `SUCCESS` |

Measured on a physical site host: 9 to 15 s per Jetson image. The
whole start must stay within the 480 s of the OAR prologue
(`Start experiment <id> done in <N>s`).

The user finds the outcome in `~/.iot-lab/<exp id>/log/user-image.log`
(`<reference>: pulled in <N>s for <nodes>`, or why the default image).

## Which image a node runs

On the site host:

```bash
docker exec nfs findmnt -no OPTIONS /iotlab/images/<ip>/image | tr , '\n' | grep lowerdir
cat /iotlab/data/user-images/<user>/<exp id>/<flavour>/*/.complete     # reference and image id
```

`lowerdir=/iotlab/user-images/<user>/<exp id>/...`: the user image;
`lowerdir=/iotlab/oci/open/<flavour>/<version>`: the default image. On the
node, a file of the user image (e.g. `/etc/iotlab-custom-image` of the
`open-linux-custom` images) tells the same. The kernel and the initrd are
always those of the deployed version.

## Why the default image

| Message (where) | Cause | Fix |
|-----------------|-------|-----|
| `refused (exit 1) ... unauthorized: authentication required` (site manager, user log) | image name wrong, or private image: Docker Hub answers the same for both | check the name on Docker Hub; public images only |
| `refused: registry not allowed` (`iotlab-user-image`) | registry not in `install_user_image_registries` | push to Docker Hub, or extend the list |
| `too large` (exit 3) | download over `install_user_image_max_download_size` (4 GiB) or unpacked over `install_user_image_max_size` (8 GiB) | smaller image |
| `image platform linux/..., expected ...` | built for another platform | `--platform` of the node type (`open-linux-custom` Makefile) |
| `no org.iot-lab.linux-base.version label` | not built FROM an IoT-LAB image | `FROM` the IoT-LAB open Linux image of the type |
| `user image ... not used, default image: image built on base version X, the node boots the kernel of base version Y` (nfsd) | built on another version than the one deployed | rebuild FROM the deployed tag, compare `.base-version` |
| `user image ... not used, default image: image for <flavour>` (nfsd) | image of another node type | one image per node type (`-l` per type) |
| `<node>: can't boot <reference>, default image` (user log) | archi without flavour (`USER_IMAGE_FLAVOURS`) | not an open Linux node, or a type missing from `open_linux_rootfs_targets` |
| `Pull of ... failed: default image: TimeoutError` (site manager) | site host unreachable on 2222 | firewall rule, see above and [SSH](SSH.md) |
| `no site host to pull it` | `HOST_POWER` empty in the site manager | `configure_site_manager` |
| `no root filesystem image deployed, user image ... not used` (nfsd, error) | the node has no deployed version | `deploy_rootfs_images` with a tag for its type |

Test a pull by hand on the site host, with a free experiment id (remove its
directory after):

```bash
iotlab-user-image pull <user> 9999 <flavour> <reference>; echo "exit $?"
rm -rf /iotlab/data/user-images/<user>/9999
```

Exit 0 and the path printed: the pull works, look at the site manager and
nfsd side.

## After the experiment

```bash
ls /iotlab/data/user-images/<user>/                 # <exp id> removed by stop.py
journalctl -t nfsd | grep "user image removed"
```

Directories of experiments that did not stop cleanly stay: remove them
once the experiment is gone from OAR.

## The Docker image cache

The pulled user images stay in the Docker of the site host, so the next
image on the same IoT-LAB base only downloads its own layers:

```bash
cat /iotlab/data/user-images/.docker-cache.json     # reference: last use (epoch)
docker image ls | grep -v fitiotlab
iotlab-user-image gc; journalctl -t iotlab-user-image | grep "cache:"
```

`gc` (after each pull and daily) removes the images unused for 7 days,
then the least recently used beyond 20 (`install_user_image_cache_*`),
never the other images of the host.
