import type { EngineInterface, Register } from 'claude-code'

// Rebuilds the reader and opens it in the default browser.
async function openWiki($: EngineInterface) {
  try {
    const done = await $.process.run(['python3', '-E', `${$.plugin.root}/scripts/memorypedia.py`, '--open'])
    if (done.exitCode === 0) return 'Memorypedia opened.'
    $.ui.toast(`Memorypedia: ${done.stderr.trim().split('\n').pop()}`)
  } catch (err) {
    $.ui.toast(`Memorypedia: ${err}`)
  }
  return 'Memorypedia did not open.'
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'wiki', description: 'Open Memorypedia' })
    return next(e)
  })

  on('command.run', { command: 'wiki' }, async $ => {
    return { text: await openWiki($) }
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) return next(e)
    // Other mods share this slot, so keep their rows.
    const below = await next(e).catch(() => undefined)
    const { Box, Button } = $.ui.resolve(e)
    return (
      <Box flexDirection="column">
        {below}
        <Box justifyContent="flex-end">
          <Button key="wiki" plain label="✦ Open Memorypedia ✦ " onPress={() => openWiki($)} />
        </Box>
      </Box>
    )
  })
}
