# Linux-on-Android: Alpine userland in a chroot on an Android emulator.
# Run `make help` for the list of targets.

S := scripts
SSH_CFG := cache/ssh/config

.PHONY: help all setup avd up rootfs deploy provision shell ssh-up ssh status stop down clean nuke os-build os-run os-books os-update os-ssh os-down app app-books app-kiosk vm-setup vm-up vm-ssh vm-desktop vm-down

help: ## Show this help
	@awk 'BEGIN{FS=":.*## "} /^[a-z-]+:.*## /{printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

all: setup avd up rootfs deploy provision ## Everything, end to end
	@echo; echo "Done. Try: make shell"

setup: ## Install JDK, Android cmdline-tools, adb, emulator, system image
	@bash $(S)/01-setup-sdk.sh

avd: ## Create the Android Virtual Device (FORCE=1 to recreate)
	@bash $(S)/02-create-avd.sh

up: ## Boot the emulator and switch adb to root (HEADLESS=1 for no window)
	@bash $(S)/03-start-emulator.sh

rootfs: ## Download + verify the Alpine minirootfs
	@bash $(S)/04-fetch-rootfs.sh

deploy: ## Push and unpack the rootfs on the device (FORCE=1 to reinstall)
	@bash $(S)/05-deploy.sh

provision: ## apk update + install packages inside Linux
	@bash $(S)/06-provision.sh

# make expands $(...) inside CMD itself; write $$ for a literal $, or call
# scripts/shell.sh 'cmd' directly.
shell: ## Interactive shell inside Linux (or: make shell CMD="uname -a")
	@if [ -n "$$CMD" ]; then bash $(S)/shell.sh "$$CMD"; else bash $(S)/shell.sh; fi

ssh-up: ## Start sshd inside Linux + adb port forward
	@bash $(S)/07-ssh.sh

ssh: ssh-up ## SSH from the Mac into Linux-on-Android
	@ssh -F $(SSH_CFG) android-linux

status: ## Show chroot mounts and processes
	@bash -c 'source $(S)/lib.sh; ensure_root; dsh "sh $$DEVICE_BIN/linux.sh status"'

stop: ## Stop chroot processes and unmount (emulator keeps running)
	@bash -c 'source $(S)/lib.sh; ensure_root; dsh "sh $$DEVICE_BIN/linux.sh stop"'

down: ## Stop Linux and shut the emulator down
	@bash $(S)/down.sh

# --- bookOS as a Linux OS (Alpine + cage kiosk) in a phone-shaped QEMU emulator ---
os-build: ## OS: build the bookOS Linux image (FORCE=1 rebuilds)
	@bash $(S)/os.sh build

os-run: ## OS: boot bookOS in a phone window (SIZE=phone|small|large|ereader|tablet|tablet-land|WxH)
	@bash $(S)/os.sh run

os-books: ## OS: copy books/*.epub into the running bookOS
	@bash $(S)/os.sh books

os-update: ## OS: reinstall the bookOS app after editing it (no rebuild)
	@bash $(S)/os.sh update

os-ssh: ## OS: developer shell inside bookOS
	@bash $(S)/os.sh ssh

os-down: ## OS: power bookOS off
	@bash $(S)/os.sh down

# --- bookOS: ebook reader app for any Android phone/emulator ---
app: ## App: build + install + launch the bookOS ebook reader
	@bash $(S)/08-app.sh install

app-books: ## App: push books/*.epub to the device
	@bash $(S)/08-app.sh books

app-kiosk: ## App: make bookOS the launcher, an ebook-only device (OFF=1 to undo)
	@bash $(S)/08-app.sh kiosk

# --- Plain Linux VM: Alpine's own kernel + init in QEMU (no Android) ---
vm-setup: ## VM: install QEMU, fetch Alpine cloud image, make disk (FORCE=1 wipes)
	@bash $(S)/vm-setup.sh

vm-up: ## VM: boot Alpine headless, wait for SSH
	@bash $(S)/vm-up.sh

vm-ssh: vm-up ## VM: SSH into the Alpine VM
	@ssh -F cache/vm/ssh_config $${VM_NAME:-alpine-vm}

vm-desktop: ## VM: install Xfce + reboot into a window (VM_GUI=0 make vm-up for headless)
	@bash $(S)/vm-desktop.sh

vm-down: ## VM: ACPI shutdown
	@bash $(S)/vm-down.sh

clean: ## Delete downloaded files and logs
	rm -rf cache logs

nuke: down ## Also delete the AVD (system image stays installed)
	@bash -c 'source $(S)/lib.sh; "$$(avdmanager_bin)" delete avd -n "$$AVD_NAME" || true'
