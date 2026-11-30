import { StatusBar } from 'expo-status-bar'
import { useEffect, useState } from 'react'
import { Linking, useColorScheme, View } from 'react-native'
import { SafeAreaProvider } from 'react-native-safe-area-context'

import { prepareActivityChannels } from './src/activity'
import { forgetPairing, loadPairing, type Pairing, pairingFromDeepLink, savePairing } from './src/pairing'
import { PairScreen } from './src/PairScreen'
import { forgetPush } from './src/push'
import { ScoutScreen } from './src/ScoutScreen'
import { type PageAppearance, SHELL_COLORS, ShellColorsContext } from './src/theme'

export default function App() {
  // undefined while the saved pairing is read; null when this phone is not paired yet.
  const [pairing, setPairing] = useState<null | Pairing | undefined>(undefined)
  // The page's own theme once it reports it (Scout may be set to light or dark regardless of the
  // phone); the phone's setting until then and on the pairing screen.
  const [page, setPage] = useState<null | PageAppearance>(null)
  const system = useColorScheme() === 'dark' ? 'dark' : 'light'
  const mode = (pairing && page?.mode) || system
  const colors = SHELL_COLORS[mode]
  const background = (pairing && page?.background) || colors.background

  const pair = (next: Pairing) => {
    setPairing(next)
    void savePairing(next)
  }

  useEffect(() => {
    void prepareActivityChannels()
  }, [])

  useEffect(() => {
    // A pairing deep link (a QR scanned with the Camera app) pairs on open, else the saved one.
    void Linking.getInitialURL().then(async url => {
      const linked = url ? pairingFromDeepLink(url) : null

      if (linked) {
        pair(linked)
      } else {
        setPairing(await loadPairing())
      }
    })

    const subscription = Linking.addEventListener('url', ({ url }) => {
      const linked = pairingFromDeepLink(url)

      if (linked) {
        pair(linked)
      }
    })

    return () => subscription.remove()
  }, [])

  const unpair = () => {
    setPairing(null)
    setPage(null)
    void forgetPush().then(forgetPairing)
  }

  return (
    <SafeAreaProvider>
      <ShellColorsContext.Provider value={colors}>
        <StatusBar style={mode === 'dark' ? 'light' : 'dark'} />
        <View style={{ backgroundColor: background, flex: 1 }}>
          {pairing === undefined ? null : pairing ? (
            // A new pairing (another computer, or a new token for the same one) is a fresh page.
            <ScoutScreen
              background={background}
              key={`${pairing.appUrl ?? pairing.baseUrl} ${pairing.token}`}
              onAppearance={setPage}
              onUnpair={unpair}
              pairing={pairing}
            />
          ) : (
            <PairScreen onPaired={pair} />
          )}
        </View>
      </ShellColorsContext.Provider>
    </SafeAreaProvider>
  )
}
