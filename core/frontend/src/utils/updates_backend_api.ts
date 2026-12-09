import use_nixos_updates from '@/utils/updates_backend'
import * as VersionChooserDocker from '@/utils/version_chooser'

/** Restarting the core means a different endpoint depending on the backend. */
async function restartCore(): Promise<void> {
  if (use_nixos_updates) {
    // On request, so the generation-based client is a chunk a vehicle without a
    // NixOS host never fetches.
    const { restartCore: restart } = await import('@/utils/version_chooser_nixos')
    return restart()
  }

  return VersionChooserDocker.restartCore()
}

export { restartCore }
