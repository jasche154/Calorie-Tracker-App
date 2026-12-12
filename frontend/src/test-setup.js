import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

// Without vitest globals Testing Library cannot register its own cleanup.
afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
})
