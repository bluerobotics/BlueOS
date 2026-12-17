import VueRouter from 'vue-router'

import { Entry } from '@/router/routes'

// Pages load their data after navigation, so keep looking for a while
async function waitFor<T>(find: () => T | undefined, timeout = 10000): Promise<T | undefined> {
  for (let elapsed = 0; elapsed < timeout; elapsed += 250) {
    const found = find()
    if (found) return found
    await new Promise((resolve) => { setTimeout(resolve, 250) })
  }
  return undefined
}

// Opens the page or app bar menu of an entry, clicks its tabs and flashes the element
export default async function openLocation(entry: Entry, router: VueRouter): Promise<void> {
  if (entry.button) {
    document.querySelector<HTMLElement>(entry.button)?.click()
  } else if (entry.path && router.currentRoute.path !== entry.path) {
    await router.push(entry.path)
  }
  for (const title of entry.click_tabs ?? []) {
    const tab = await waitFor(() => [...document.querySelectorAll<HTMLElement>('.v-tab')]
      .find((element) => element.textContent?.trim().startsWith(title)))
    // The menu did not open, like the Internet menu outside pirate mode, so its anchor will not show up either
    if (!tab) return
    tab.click()
  }
  const { anchor } = entry
  if (!anchor) return
  const target = await waitFor(() => document.querySelector<HTMLElement>(anchor))
  if (!target) return
  target.scrollIntoView({ block: 'center', behavior: 'smooth' })
  target.animate([{ outline: '3px solid orange' }, { outline: '3px solid transparent' }], { duration: 2500 })
}
