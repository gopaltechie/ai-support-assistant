import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { toBlocks } from './blocks'
import { RichText } from './richtext'

describe('toBlocks', () => {
  it('groups lists and joins wrapped paragraph lines', () => {
    expect(toBlocks('Intro line\ncontinues\n\n- one\n- two\n\n1. first\n2. second')).toEqual([
      { kind: 'p', text: 'Intro line continues' },
      { kind: 'ul', items: ['one', 'two'] },
      { kind: 'ol', items: ['first', 'second'] },
    ])
  })
})

describe('RichText', () => {
  it('never turns model output into HTML', () => {
    const { container } = render(
      <RichText text={'<img src=x onerror=alert(1)> <script>alert(2)</script>'} maxCitation={0} />,
    )
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('script')).toBeNull()
    expect(container.textContent).toContain('<script>alert(2)</script>')
  })

  it('renders bold and code, and links only real citation markers', async () => {
    const onCite = vi.fn()
    render(<RichText text={'Use **30 days** with `RMA` [1] but not [7].'} onCite={onCite} maxCitation={2} />)
    expect(screen.getByText('30 days').tagName).toBe('STRONG')
    expect(screen.getByText('RMA').tagName).toBe('CODE')
    await userEvent.click(screen.getByRole('button', { name: 'Open source 1' }))
    expect(onCite).toHaveBeenCalledWith(1)
    expect(screen.queryByRole('button', { name: 'Open source 7' })).toBeNull()
    expect(screen.getByText(/\[7\]/)).toBeInTheDocument()
  })
})
