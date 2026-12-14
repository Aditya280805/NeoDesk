import { Moon, Sun } from 'lucide-react'
import { useTheme } from 'next-themes'
import { flushSync } from 'react-dom'
import { transitionBetweenViews } from '@/lib/viewTransition'

export default function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme()

  function changeTheme(control: HTMLButtonElement) {
    const theme = resolvedTheme === 'dark' ? 'light' : 'dark'
    if (!CSS.supports('selector(:active-view-transition-type(appearance))')) {
      setTheme(theme)
      return
    }

    const bounds = control.getBoundingClientRect()
    const root = document.documentElement
    root.style.setProperty('--theme-x', (bounds.left + bounds.width / 2) + 'px')
    root.style.setProperty('--theme-y', (bounds.top + bounds.height / 2) + 'px')
    void transitionBetweenViews(async () => {
      flushSync(() => setTheme(theme))
    }, 'appearance')
  }

  // Both states render on the server. The pre-paint theme class chooses the visible one.
  return <button type="button" className="theme-switch"
    onClick={event => changeTheme(event.currentTarget)}>
    <span className="theme-to-dark" title="Use dark theme">
      <Moon size={19} aria-hidden="true"/><span className="sr-only">Use dark theme</span>
    </span>
    <span className="theme-to-light" title="Use light theme">
      <Sun size={19} aria-hidden="true"/><span className="sr-only">Use light theme</span>
    </span>
  </button>
}

