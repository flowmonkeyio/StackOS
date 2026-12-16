import type { StackOsNavItem } from './nav'

export const appPages: StackOsNavItem[] = [
  { key: 'overview', label: 'Overview', to: '/', icon: 'home' },
  { key: 'accounts', label: 'Accounts', to: '/accounts', icon: 'key' },
  { key: 'backups', label: 'Backups', to: '/setup', icon: 'database' },
  { key: 'patterns', label: 'Patterns', to: '/patterns', icon: 'light-bulb', matchPrefix: true },
]

export const projectsPage: StackOsNavItem = {
  key: 'projects', label: 'Projects', to: '/?view=projects', icon: 'folder',
}
