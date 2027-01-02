{{/* Krateo. The image has no helm, and the conductor runs it for VNFs made of Helm charts. Fetched at start, one fixed version,
     installed only when its checksum is right. Without it, an install without internet access for example, the conductor
     starts and everything but those VNFs works; its log says so. An image that brings its own helm is left alone. */}}
{{- define "tacker.install_helm" -}}
install_helm () {
  local version=v3.22.2 arch sum
  case "$(uname -m)" in
    x86_64) arch=amd64; sum=ceb5ab7ba9f8e973a79c23fe68b5932dbf4f943cb2de0679aaf54e68794a9ffd ;;
    aarch64) arch=arm64; sum=1206981b10ab2ec836a94c9b9041712baf465d58bf89841d57366d4e04c80e7d ;;
    *) echo "helm: no checksum known for $(uname -m)" >&2; return 1 ;;
  esac
  local url="https://get.helm.sh/helm-${version}-linux-${arch}.tar.gz" dir
  dir="$(mktemp -d)" &&
  python3 -c 'import shutil, sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=60) as r, open(sys.argv[2], "wb") as f:
    shutil.copyfileobj(r, f)' "$url" "$dir/helm.tar.gz" &&
  echo "$sum  $dir/helm.tar.gz" | sha256sum -c - &&
  tar -xzf "$dir/helm.tar.gz" -C "$dir" "linux-${arch}/helm" &&
  install -m 0755 "$dir/linux-${arch}/helm" /usr/local/bin/helm &&
  rm -rf "$dir"
}
command -v helm > /dev/null || install_helm ||
  echo "WARNING: helm is not installed (download or checksum failed). VNFs made of Helm charts do not work; the rest does." >&2
{{- end -}}
