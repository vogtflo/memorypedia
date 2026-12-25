import { expect, test } from 'claude-code/testing'

for (const surface of ['terminal', 'desktop'] as const) {
  test(`the button starts the reader on ${surface}`, async ($, on) => {
    const runs: string[][] = []
    on('process.run', (_, e) => {
      runs.push([...e.argv])
      return { value: { exitCode: 0, stdout: '', stderr: '' } }
    })

    const ui = await $.ui.mount({ plugin: 'memorypedia', surface, component: 'AbovePrompt', props: { hasSurvey: false } })
    await ui.press({ key: 'wiki' })

    expect(runs.length).toBe(1)
    expect(runs[0]?.[2]?.endsWith('/scripts/memorypedia.py')).toBe(true)
    expect(runs[0]?.[3]).toBe('--open')
    await ui.unmount()
  })
}
