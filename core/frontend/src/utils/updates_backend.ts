/**
 * Which update backends this frontend should offer.
 *
 * A NixOS host keeps versions as system generations; everywhere else BlueOS is
 * a container image the version chooser owns. A guest has both: BlueOS is a
 * container on a NixOS host, so it can move either.
 *
 * The answer cannot be compiled in: a NixOS guest runs the same image as a
 * Raspbian card, so the build cannot tell them apart. The `updates` service
 * knows, because it asks the host, so it is asked once at startup and the answer
 * kept for every consumer.
 *
 * VITE_BLUEOS_UPDATES still wins when set, which is how a build that ships only
 * one backend avoids the probe.
 */
import axios from 'axios'

const DEPLOYMENT_URL = '/updates/v1.0/deployment'
const PROBE_TIMEOUT_MS = 5000

interface Deployment {
  generations: boolean
  images: boolean
}

function override(): Deployment | null {
  const configured = import.meta.env.VITE_BLUEOS_UPDATES
  if (configured === 'nixos') { return { generations: true, images: false } }
  if (configured === 'docker') { return { generations: false, images: true } }
  return null
}

let resolved: Deployment | null = override()

/**
 * Resolves both backends once, before the app renders, so that every consumer
 * can read them synchronously afterwards.
 *
 * Unreachable falls back to the image backend: Raspbian is what an image without
 * a NixOS host underneath normally runs on, and the version chooser is what
 * exists there.
 */
async function resolveUpdatesBackend(): Promise<void> {
  if (resolved !== null) {
    return
  }

  try {
    const response = await axios.get(DEPLOYMENT_URL, { timeout: PROBE_TIMEOUT_MS })
    resolved = {
      generations: response.data?.generations === true,
      images: response.data?.images !== false,
    }
  } catch {
    resolved = { generations: false, images: true }
  }
}

function useGenerations(): boolean {
  return resolved?.generations === true
}

function useImages(): boolean {
  return resolved?.images !== false
}

export { resolveUpdatesBackend, useGenerations, useImages }
