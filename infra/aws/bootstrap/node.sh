#!/usr/bin/env bash
# Testbed B: prepare one Ubuntu 24.04 machine as a Kubernetes node
# (control plane or worker) or as the load generator.
#
#   sudo bash node.sh <k8s-version> <role>      role: cp | worker | load
#
# Installs containerd (Docker's repository), kubelet/kubeadm/kubectl from
# pkgs.k8s.io at exactly <k8s-version> (the laptop testbed ran v1.37.0), and
# on the load machine Docker Engine and kubectl only. Idempotent.
set -euo pipefail
K8S_VERSION="$1"           # e.g. 1.37.0
ROLE="$2"
MINOR="${K8S_VERSION%.*}"  # e.g. 1.37
export DEBIAN_FRONTEND=noninteractive

apt-get update -q
apt-get install -y -q ca-certificates curl gpg jq chrony

# Amazon Time Sync Service (link-local NTP), so that the load generator's
# request timestamps and the cluster's event timestamps share one clock.
if ! grep -q 169.254.169.123 /etc/chrony/chrony.conf; then
  echo "server 169.254.169.123 prefer iburst minpoll 4 maxpoll 4" >> /etc/chrony/chrony.conf
  systemctl restart chrony
fi

install -m 0755 -d /etc/apt/keyrings
if [ ! -f /etc/apt/keyrings/docker.asc ]; then
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu noble stable" \
    > /etc/apt/sources.list.d/docker.list
fi
if [ ! -f /etc/apt/keyrings/kubernetes.gpg ]; then
  curl -fsSL "https://pkgs.k8s.io/core:/stable:/v${MINOR}/deb/Release.key" | gpg --dearmor -o /etc/apt/keyrings/kubernetes.gpg
  echo "deb [signed-by=/etc/apt/keyrings/kubernetes.gpg] https://pkgs.k8s.io/core:/stable:/v${MINOR}/deb/ /" \
    > /etc/apt/sources.list.d/kubernetes.list
fi
apt-get update -q
# No early "exit" in awk: apt-cache would then die of SIGPIPE, which pipefail
# turns into a failure whenever the version is not the last line listed.
PKG="$(apt-cache madison kubectl | awk -v v="$K8S_VERSION" '!p && $3 ~ "^"v"-" {print $3; p=1}')"
[ -n "$PKG" ] || { echo "kubectl $K8S_VERSION not found in pkgs.k8s.io" >&2; exit 1; }

if [ "$ROLE" = "load" ]; then
  apt-get install -y -q docker-ce docker-ce-cli containerd.io python3 python3-venv git "kubectl=$PKG"
  apt-mark hold kubectl
  usermod -aG docker ubuntu
  exit 0
fi

# Kubernetes node
swapoff -a
sed -i '/ swap / s/^/#/' /etc/fstab
cat > /etc/modules-load.d/k8s.conf <<EOF
overlay
br_netfilter
EOF
modprobe overlay
modprobe br_netfilter
cat > /etc/sysctl.d/k8s.conf <<EOF
net.bridge.bridge-nf-call-iptables  = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward                 = 1
EOF
sysctl --system >/dev/null

apt-get install -y -q containerd.io
containerd config default > /etc/containerd/config.toml
# systemd cgroup driver, as kubeadm expects (containerd 1.x and 2.x layouts)
sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml
grep -q 'SystemdCgroup = true' /etc/containerd/config.toml || \
  sed -i "/plugins.'io.containerd.cri.v1.runtime'.containerd.runtimes.runc.options/a\            SystemdCgroup = true" /etc/containerd/config.toml
systemctl restart containerd
systemctl enable containerd

apt-get install -y -q "kubelet=$PKG" "kubeadm=$PKG" "kubectl=$PKG"
apt-mark hold kubelet kubeadm kubectl
systemctl enable kubelet
echo "node ready: $ROLE, kubeadm $(kubeadm version -o short), $(containerd --version)"
