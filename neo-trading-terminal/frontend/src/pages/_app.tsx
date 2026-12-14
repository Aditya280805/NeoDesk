import '@/styles/globals.css'
import '@/styles/instrument.css'
import '@/styles/auth.css'
import '@/styles/portfolio.css'
import '@/styles/light.css'
import '@/styles/options-chat.css'
import '@/styles/options-platform.css'
import '@/styles/market.css'
import '@/styles/workspace.css'
import '@/styles/opportunities.css'
import '@/styles/appearance.css'
import type { AppProps } from 'next/app'
import { Geist, Newsreader } from 'next/font/google'
import Layout from '@/components/Layout'
import { ThemeProvider } from 'next-themes'

const geist = Geist({ subsets: ['latin'], display: 'swap' })
const newsreader = Newsreader({ subsets: ['latin'], display: 'swap' })

export default function App({ Component, pageProps }: AppProps) {
  return (
    <ThemeProvider attribute="class" defaultTheme="light" disableTransitionOnChange>
      <style jsx global>{`
        :root {
          --font-sans: ${geist.style.fontFamily}, "Segoe UI", sans-serif;
          --font-display: ${newsreader.style.fontFamily}, Georgia, serif;
        }
      `}</style>
      <Layout><Component {...pageProps} /></Layout>
    </ThemeProvider>
  )
}
