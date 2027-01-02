{{/*
Tacker reads the ETSI SOL001 common types at <directory that holds the tacker package>/etc/etsi-nfv/sol001/2.6.1/
(tacker/tosca/utils.py, tosca_tmpl_local_defs; no setting changes it). An installed, not editable, Tacker has no such
file: setup.cfg does not package etc/etsi-nfv, so every VNF package upload ends in InvalidCSAR and the package stays
CREATED. Upstream bug 2065462; the fix (review 1011289) was still open on 2027-01-01. The chart carries the file
(files/etsi-nfv, under ETSI's notice) and both daemons' start scripts put it there. Tacker is asked for the directory,
so the image's Python version is written nowhere. Remove all of this once the image's Tacker packages the file itself.
hack/validate-tacker-sol001.py runs this block.
*/}}
{{- define "tacker.sol001_place" -}}
# sol001: begin
sol001_dir="$(python3 -c 'from tacker.common import utils; print(utils.proj_root())')/etc/etsi-nfv/sol001/2.6.1" || exit 1
mkdir -p "${sol001_dir}" || exit 1
cp /tmp/etsi_nfv_sol001_common_types.yaml "${sol001_dir}/etsi_nfv_sol001_common_types.yaml" || exit 1
# sol001: end
{{- end -}}
