import { useTheme } from 'next-themes'
import { Moon, Sun } from 'lucide-react'

const appearances = [
  { value: 'light', label: 'Light', Icon: Sun },
  { value: 'dark', label: 'Dark', Icon: Moon },
] as const

export default function Settings() {
  const { resolvedTheme, setTheme } = useTheme()

  return <>
    <header className="page-heading">
      <div><h1>Settings</h1></div>
    </header>
    <section className="panel appearance-panel" aria-labelledby="appearance-title">
      <h2 id="appearance-title">Appearance</h2>
      <p>Applies across NeoDesk and is saved in this browser.</p>
      <fieldset className="appearance-options">
        <legend className="sr-only">Site theme</legend>
        {appearances.map(({ value, label, Icon }) => <label className="appearance-option" key={value}>
          <span className="appearance-preview" data-preview={value} aria-hidden="true">
            <span className="appearance-preview-sidebar"><i/><i/><i/></span>
            <span className="appearance-preview-main">
              <span className="appearance-preview-toolbar"><i/><i/></span>
              <span className="appearance-preview-grid"><i/><i/><i/></span>
              <span className="appearance-preview-table"><i/><i/><i/></span>
            </span>
          </span>
          <span className="appearance-label">
            <Icon size={17} aria-hidden="true"/>
            {label}
            <input type="radio" name="appearance" value={value} checked={resolvedTheme === value} onChange={() => setTheme(value)}/>
          </span>
        </label>)}
      </fieldset>
    </section>
  </>
}
