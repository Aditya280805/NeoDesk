import Link from 'next/link'
import { useRouter } from 'next/router'
import type { ReactNode } from 'react'
import { transitionBetweenViews } from '@/lib/viewTransition'

export function PublicLink({ href, children, className }: { href:string; children:ReactNode; className?:string }) {
  const router = useRouter()
  return <Link href={href} className={className} onNavigate={event=>{
    event.preventDefault()
    void transitionBetweenViews(async () => { await router.push(href) })
  }}>{children}</Link>
}

export function BrandMark() {
  return <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true" fill="currentColor">
    <path d="M2 32V13L10 5V24ZM13 5L23 15V31L13 21ZM26 12L34 4V23L26 31Z"/>
  </svg>
}

export function Wordmark() {
  return <><BrandMark/>NeoDesk</>
}
