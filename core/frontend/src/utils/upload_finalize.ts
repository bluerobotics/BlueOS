export interface FinalizeSuccessTarget {
  setInstallFromFilePhase(phase: 'success'): void
  install_from_file_status_text: string
}

export default function applyFinalizeSuccess(target: FinalizeSuccessTarget): void {
  target.setInstallFromFilePhase('success')
  target.install_from_file_status_text = 'Extension installed successfully'
}
