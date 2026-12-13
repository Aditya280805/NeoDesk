/** Run a navigation with the browser's view transition when motion is enabled. */
export async function transitionBetweenViews(update: () => Promise<void>, type?: string) {
  if (!document.startViewTransition || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    await update()
    return
  }

  const transition = document.startViewTransition(type ? { update, types: [type] } : update)
  await transition.updateCallbackDone
}
