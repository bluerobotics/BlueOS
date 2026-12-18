const KRAKEN_API_V2_URL = '/kraken/v2.0'

export function validateIdentifier(input: string): (true | string) {
  // Identifiers should be two words separated by a period
  // They can contain lower and uppercase characters, but cannot begin with a number
  if (/\s/.test(input)) {
    return 'This field must not contain whitespace.'
  }
  const name_validator = '[A-Za-z][A-Za-z0-9]+'
  const regex = RegExp(`^${name_validator}\\.${name_validator}$`)
  if (regex.test(input)) {
    return true
  }
  return 'This field must contain two words separated by a period. Numbers are allowed after the first character.'
}

export function validateImageName(input: string): (true | string) {
  // See https://github.com/distribution/reference/blob/main/reference.go
  const path_part_regex = /^[a-z0-9]+((\.|_|__|-+)[a-z0-9]+)*$/
  // Mirrors the Docker reference domain grammar (IPv6 hosts are not supported)
  const domain_regex = /^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]+)?$/

  if (!input) return 'Name must not be empty'
  if (/\s/.test(input)) return 'Name must not contain whitespace'

  const parts = input.split('/')

  for (const [i, part] of parts.entries()) {
    if (i === 0 && parts.length >= 2) {
      // note the domain is optional; we could just have a path.
      // But if a domain is present, it has looser parsing rules.
      if (!domain_regex.test(part)) {
        return 'Name has an invalid domain'
      }
    } else if (i === parts.length - 1 && part.includes(':')) {
      return 'Name must not contain a tag'
    } else if (!path_part_regex.test(part)) {
      return 'Name is invalid'
    }
  }

  return true
}

export function isPermissionsObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

// The backend only accepts a JSON object. An absent label means no permissions; any other bad value throws.
export function parsePermissions(label: string | null | undefined): Record<string, unknown> {
  if (!label) {
    return {}
  }
  let reason = 'it is not a JSON object'
  try {
    const parsed = JSON.parse(label)
    if (isPermissionsObject(parsed)) {
      return parsed
    }
  } catch (error) {
    reason = String(error)
  }
  console.warn('Ignoring invalid permissions label', label, reason)
  throw new Error(`Invalid permissions: ${reason}`)
}

export function permissionsBody(label: string | null | undefined): string {
  return JSON.stringify(parsePermissions(label))
}

export function userPermissionsBody(label: string | null | undefined): string {
  const parsed = parsePermissions(label)
  return Object.keys(parsed).length > 0 ? JSON.stringify(parsed) : ''
}

export function extensionUrl(...segments: string[]): string {
  return `${KRAKEN_API_V2_URL}/extension/${segments.map(encodeURIComponent).join('/')}`
}

export interface PastedExtensionFields {
  identifier: string
  name: string
  docker: string
  tag: string
  permissions?: string
}

// Copies the fields of a pasted extension config into `extension`.
// The identifier and docker fields are locked when editing, so they are kept.
// Returns the parsed permissions to show in the editor, or null when the text is not an extension config.
export function applyPastedConfig(
  extension: PastedExtensionFields,
  text: string,
  isEditing: boolean,
): { permissions?: Record<string, unknown>, error?: string } | null {
  let config
  try {
    config = JSON.parse(text)
  } catch {
    return null
  }
  if (!(config?.identifier && config.name && config.docker && config.tag)) {
    return null
  }

  const permissions = typeof config.permissions === 'string' || !config.permissions
    ? config.permissions
    : JSON.stringify(config.permissions)
  let parsed: Record<string, unknown> | undefined
  if (permissions) {
    try {
      parsed = parsePermissions(permissions)
    } catch (error) {
      return { error: error instanceof Error ? error.message : String(error) }
    }
  }

  if (!isEditing) {
    extension.identifier = config.identifier
    extension.docker = config.docker
  }
  extension.name = config.name
  extension.tag = config.tag
  if (permissions) {
    extension.permissions = permissions
  }
  return { permissions: parsed }
}
