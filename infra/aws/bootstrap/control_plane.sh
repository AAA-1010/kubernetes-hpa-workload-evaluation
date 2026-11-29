#!/usr/bin/env bash
# Testbed B: initialise the control plane, install the pod network (Flannel)
# and Metrics Server (same version and flag as on the laptop).
#
#   sudo bash control_plane.sh <k8s-version> <metrics-server-version> <flannel-version>
set -euo pipefail
K8S_VERSION="$1"
METRICS_VERSION="$2"
FLANNEL_VERSION="$3"
export KUBECONFIG=/etc/kubernetes/admin.conf

if [ ! -f /etc/kubernetes/admin.conf ]; then
  kubeadm init --kubernetes-version "v${K8S_VERSION}" \
    --apiserver-advertise-address 10.42.1.10 \
    --pod-network-cidr 10.244.0.0/16
fi
mkdir -p /home/ubuntu/.kube
cp /etc/kubernetes/admin.conf /home/ubuntu/.kube/config
chown -R ubuntu:ubuntu /home/ubuntu/.kube

kubectl apply -f "https://github.com/flannel-io/flannel/releases/download/${FLANNEL_VERSION}/kube-flannel.yml"
kubectl apply -f "https://github.com/kubernetes-sigs/metrics-server/releases/download/${METRICS_VERSION}/components.yaml"
if ! kubectl -n kube-system get deployment metrics-server -o jsonpath='{.spec.template.spec.containers[0].args}' | grep -q kubelet-insecure-tls; then
  kubectl -n kube-system patch deployment metrics-server --type=json \
    -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
fi
kubeadm token create --print-join-command > /home/ubuntu/join.sh
chown ubuntu:ubuntu /home/ubuntu/join.sh
echo "control plane ready"
