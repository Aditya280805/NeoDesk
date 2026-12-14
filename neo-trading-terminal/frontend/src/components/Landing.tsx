import { PublicLink as Link, Wordmark } from './PublicLink'
import { useRef, useState } from 'react'
import { ArrowUpRight, ArrowDown, Plus, Menu, Wallet, X } from 'lucide-react'
import ThemeToggle from './ThemeToggle'
import MarketPreview from './MarketPreview'
import { IndexTicker, LossFigures, steps, tools } from './LandingSamples'
import styles from './Landing.module.css'

const facts = [
  ['Practice funds', '₹1,00,000 in virtual cash for every new account'],
  ['Markets', 'NSE and BSE stocks, indices, futures and options'],
  ['Broker link', 'Connect Kotak Neo to see your holdings and quotes'],
  ['AI assistant', 'Read-only. It explains and reviews, it never places orders'],
]

const goals = [
  ['“I’ve never placed a trade.”', 'Practise with virtual cash before you use your own.', 'Start paper trading'],
  ['“Options confuse me.”', 'Build a strategy and see what it pays at every price.', 'Open the options lab'],
  ['“I hold stocks and want income.”', 'Rank covered calls and collars on what you own.', 'See income ideas'],
  ['“Would this have worked last year?”', 'Backtest a strategy on past NSE prices.', 'Run a backtest'],
  ['“Is my portfolio too concentrated?”', 'See position weights and where the risk sits.', 'Check portfolio risk'],
  ['“What does theta mean for me?”', 'Ask the assistant and get an answer in plain English.', 'Ask a question'],
]

const questions = [
  ['Do I need a broker account?', 'Paper trading only needs a NeoDesk account. You can connect Kotak Neo to view your broker portfolio and quotes.'],
  ['Does paper trading use real money?', 'No. Paper orders use virtual funds and stay inside NeoDesk.'],
  ['Which markets can I explore?', 'Stocks and indices on NSE and BSE, plus NSE futures and options with their option chains.'],
  ['Are the prices on this page live?', 'No, this page uses simulated prices. Inside the terminal every price shows its data source.'],
  ['Can the AI assistant place orders?', 'No. The assistant has read-only access for explaining options and reviewing your portfolio.'],
  ['Is NeoDesk investment advice?', 'No. NeoDesk is an analysis and practice tool. It doesn’t recommend securities, and its rankings are not buy or sell calls.'],
]

const shell = `wrap ${styles.shell}`

function StartLink({ label = 'Start paper trading' }: { label?: string }) {
  return <Link className={`btn ${styles.cta}`} href="/signup/">{label} <ArrowUpRight size={16} aria-hidden="true"/></Link>
}

function Brand() {
  return <a className={styles.brand} href="#home">
    <Wordmark/>
  </a>
}

function Platform({ selected, onSelect }: { selected: number, onSelect: (index: number) => void }) {
  const Sample = tools[selected].sample
  return <section className={styles.chapter} id="platform">
    <div className={shell}>
      <h2>Explore the platform</h2>
      <div className={styles.tools}>
        <div>{tools.map(({ Icon, title, description }, i) =>
          <button key={title} type="button" aria-pressed={selected === i} aria-controls="tool-preview" onClick={() => onSelect(i)}>
            <Icon size={23} strokeWidth={1.7} aria-hidden="true"/>
            <span><strong>{title}</strong>{description}</span>
          </button>)}
        </div>
        <div className={styles.sample} id="tool-preview" data-ui aria-live="polite">
          <div key={selected} className={styles.swap}>
            <Sample/>
            <small>Illustrative data</small>
          </div>
        </div>
      </div>
    </div>
  </section>
}

function HowItWorks() {
  const [step, setStep] = useState(0)
  const Sample = steps[step].sample
  return <section className={`${styles.chapter} ${styles.practice}`} id="start">
    <div className={shell}>
      <h2>How it works</h2>
      <div className={styles.tools}>
        <div className={styles.practiceSteps}>
          <ol className={styles.steps}>
            {steps.map(({ text }, i) => <li key={text}>
              <button type="button" aria-pressed={step === i} aria-controls="step-preview" onClick={() => setStep(i)}>{text}</button>
            </li>)}
          </ol>
          <StartLink/>
        </div>
        <div className={`${styles.sample} ${styles.tradeSample}`} id="step-preview" data-ui aria-live="polite">
          <div key={step} className={styles.swap}><Sample/></div>
        </div>
      </div>
    </div>
  </section>
}

export default function Landing() {
  const [open, setOpen] = useState(false)
  const [tool, setTool] = useState(0)
  const menu = useRef<HTMLButtonElement>(null)
  return <div className={styles.page} id="home">
    <header className={`nav ${styles.header}`} onKeyDown={event => {
      if (event.key === 'Escape' && open) {
        setOpen(false)
        menu.current?.focus()
      }
    }}>
      <a className={`skip-link ${styles.skip}`} href="#intro">Skip to content</a>
      <div className={shell}>
        <Brand />
        <nav aria-label="Main" id="landing-nav" data-open={open} onClick={() => setOpen(false)}>
          <a href="#platform">Platform</a><a href="#start">How it works</a><a href="#goals">Use cases</a><a href="#faq">FAQ</a>
        </nav>
        <div className={styles.account}>
          <ThemeToggle/>
          <Link href="/login/">Sign in</Link>
          <StartLink label="Get started"/>
          <button className={`nav__toggle ${styles.menu}`} type="button" ref={menu} onClick={event => {
            setOpen(!open)
            if (!open && event.detail === 0) {
              requestAnimationFrame(() => document.querySelector<HTMLAnchorElement>('#landing-nav a')?.focus())
            }
          }} aria-expanded={open} aria-controls="landing-nav" aria-label="Navigation">
            {open ? <X aria-hidden="true"/> : <Menu aria-hidden="true"/>}
          </button>
        </div>
      </div>
      <IndexTicker/>
    </header>
    <main>
      <section className={styles.hero}>
        <div className={shell}>
          <div className="hero-text">
            <div className={styles.copy} id="intro" tabIndex={-1}>
              <a className={styles.news} href="#platform" onClick={() => setTool(2)}>
                <b>New</b> Short puts and collars now ranked
              </a>
              <h1>Indian markets.<br/><span>One trading desk.</span></h1>
              <p>Track stocks, test options strategies and practise trading with ₹1,00,000 in virtual funds.</p>
              <div className={styles.actions}>
                <StartLink/>
                <a href="#platform">Explore tools <ArrowDown size={16} aria-hidden="true"/></a>
              </div>
            </div>
            <MarketPreview/>
          </div>
        </div>
      </section>
      <section className={styles.factRow} aria-label="At a glance">
        <dl className={shell}>
          {facts.map(([term, detail]) => <div key={term}><dt>{term}</dt><dd>{detail}</dd></div>)}
        </dl>
      </section>
      <Platform selected={tool} onSelect={setTool}/>
      <HowItWorks/>
      <section className={styles.goals} id="goals">
        <div className={shell}>
          <div className={styles.goalsHead}>
            <h2>Where do you want to start?</h2>
            <p>Most people arrive with one of these questions. Each has a tool built for it.</p>
          </div>
          <ul className={styles.goalGrid}>
            {goals.map(([quote, detail, action]) => <li key={quote}>
              <strong>{quote}</strong>
              <p>{detail}</p>
              <Link href="/signup/">{action} <ArrowUpRight size={15} aria-hidden="true"/></Link>
            </li>)}
          </ul>
        </div>
      </section>
      <section className={styles.risk} aria-labelledby="risk-title">
        <div className={shell}>
          <div>
            <h2 id="risk-title">Practise before you put money on the line.</h2>
            <p>SEBI studied individual traders in equity futures and options from FY22 to FY24. Nine out of ten made a net loss.
              Paper trading lets you learn how options behave without paying for the lesson.</p>
            <small>Source: SEBI study of individual F&amp;O traders, September 2024.</small>
          </div>
          <figure>
            <LossFigures/>
            <figcaption><strong>9 in 10</strong> individual F&amp;O traders lost money</figcaption>
          </figure>
        </div>
      </section>
    </main>
    <footer className={`closing ${styles.closing}`} id="faq">
      <div className={shell}>
        <div className={styles.closingContent}>
          <h2>Common questions</h2>
          <div className={styles.tools}>
            <div>{questions.map(([title, body]) => <details key={title}>
              <summary>{title}<Plus size={18} aria-hidden="true"/></summary><p>{body}</p>
            </details>)}</div>
            <div className={styles.signupCall} data-ui>
              <Wallet size={26} aria-hidden="true"/>
              <p>Practice account</p>
              <strong>₹1,00,000</strong>
              <p>Starting balance in virtual funds</p>
              <StartLink/>
            </div>
          </div>
        </div>
        <div className={styles.footerLinks}>
          <div className={styles.footerBrand}>
            <Brand/>
            <p>Market analysis and paper trading for Indian markets.</p>
          </div>
          <nav aria-label="Platform">
            <h3>Platform</h3>
            {tools.map(({ title }, i) => <a key={title} href="#platform" onClick={() => setTool(i)}>{title}</a>)}
          </nav>
          <nav aria-label="Account">
            <h3>Account</h3>
            <Link href="/signup/">Get started</Link>
            <Link href="/login/">Sign in</Link>
            <a href="#start">How it works</a>
            <a href="#faq">FAQ</a>
          </nav>
        </div>
        <p className={styles.disclaimer}>
          NeoDesk is a market analysis and paper-trading tool. It is not a SEBI-registered investment adviser or research analyst,
          and nothing on NeoDesk is a recommendation to buy or sell a security. Prices on this page are simulated. Investments in the
          securities market are subject to market risks. Read all related documents carefully before investing.
        </p>
      </div>
    </footer>
  </div>
}
