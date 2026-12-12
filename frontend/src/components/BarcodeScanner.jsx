import { useEffect, useRef } from 'react'

const FORMATS = ['ean_13', 'ean_8', 'upc_a', 'upc_e']
const SCAN_INTERVAL_MS = 300
const DENIED = 'Camera access was not allowed. Type the digits printed under the barcode instead.'
const UNAVAILABLE = 'The camera could not be started. Type the digits printed under the barcode instead.'

/**
 * Shows the rear camera and reports the first barcode it reads. The camera is released as soon
 * as a code is found or this component is removed. Needs a browser with BarcodeDetector; it
 * cannot run in jsdom, so it is kept small and separate from the tested lookup form.
 */
export default function BarcodeScanner({ onDetected, onError }) {
  const videoRef = useRef(null)
  // The camera starts once per mount, but must report to the callbacks of the latest render.
  const callbacks = useRef({ onDetected, onError })
  useEffect(() => { callbacks.current = { onDetected, onError } })

  useEffect(() => {
    let stream = null
    let timer = null
    let isStopped = false
    const stop = () => {
      isStopped = true
      clearInterval(timer)
      stream?.getTracks().forEach((track) => track.stop())
    }

    async function start() {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } })
        // Closed while the permission prompt was still open: release the camera straight away.
        if (isStopped) return stop()
        const detector = new window.BarcodeDetector({ formats: FORMATS })
        const video = videoRef.current
        video.srcObject = stream
        await video.play()
        // Closed while the video was starting: stop() has already run, so do not start the timer.
        if (isStopped) return
        timer = setInterval(async () => {
          const found = await detector.detect(video).catch(() => [])
          if (isStopped || found.length === 0) return
          stop()
          callbacks.current.onDetected(found[0].rawValue)
        }, SCAN_INTERVAL_MS)
      } catch (err) {
        const wasOpen = !isStopped
        stop()
        if (wasOpen) callbacks.current.onError(err.name === 'NotAllowedError' ? DENIED : UNAVAILABLE)
      }
    }
    start()
    return stop
  }, [])

  return <video ref={videoRef} className="scanner" muted playsInline aria-label="Camera view. Point it at the barcode." />
}
