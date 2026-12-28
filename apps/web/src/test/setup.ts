import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// jsdom does not implement layout APIs the UI uses.
Element.prototype.scrollIntoView = () => {}

afterEach(() => cleanup())
