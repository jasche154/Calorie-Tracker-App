import { useState } from 'react'
import { api } from '../api'
import BarcodeScanner from './BarcodeScanner'

// Same rule as the API: EAN-8 up to GTIN-14.
const BARCODE = /^[0-9]{8,14}$/

/** Find one product by its barcode: typed digits always, the camera where the browser can read barcodes. */
export default function BarcodeLookup({ onFound }) {
  const [isOpen, setIsOpen] = useState(false)
  const [isScanning, setIsScanning] = useState(false)
  const [code, setCode] = useState('')
  const [status, setStatus] = useState({ state: 'idle' }) // idle | looking | error
  const canScan = 'BarcodeDetector' in window
  const isLooking = status.state === 'looking'

  const fail = (text) => setStatus({ state: 'error', text })

  function close() {
    setIsOpen(false)
    setIsScanning(false) // unmounting the scanner releases the camera
    setStatus({ state: 'idle' })
  }

  async function lookUp(typed) {
    const digits = String(typed).replace(/\s/g, '')
    if (!BARCODE.test(digits)) return fail('A barcode is 8 to 14 digits. Check the number printed under the bars.')
    setStatus({ state: 'looking' })
    try {
      onFound(await api.findBarcode(digits))
      setCode('')
      close()
    } catch (err) {
      fail(err.status === 404 ? `No food found for barcode ${digits}. Search by name or create a custom food.` : err.message)
    }
  }

  function handleDetected(scanned) {
    setIsScanning(false)
    setCode(scanned)
    lookUp(scanned)
  }

  if (!isOpen) {
    return <button type="button" className="ghost" onClick={() => setIsOpen(true)}>Scan or type a barcode</button>
  }
  return (
    <div className="barcode" role="group" aria-label="Barcode lookup">
      <form className="search" noValidate onSubmit={(e) => { e.preventDefault(); if (!isLooking) lookUp(code) }}>
        <input
          inputMode="numeric" autoComplete="off" placeholder="Barcode digits" aria-label="Barcode digits"
          value={code} onChange={(e) => setCode(e.target.value)}
        />
        <button type="submit" aria-disabled={isLooking}>{isLooking ? 'Looking up…' : 'Look up'}</button>
      </form>
      {isScanning && <BarcodeScanner onDetected={handleDetected} onError={(text) => { setIsScanning(false); fail(text) }} />}
      {status.state === 'error' && <p className="error" role="alert">{status.text}</p>}
      {!canScan && <p className="muted small">Camera scanning is not available in this browser. Type the digits printed under the barcode.</p>}
      <div className="actions">
        {canScan && (
          <button type="button" onClick={() => { setStatus({ state: 'idle' }); setIsScanning(!isScanning) }}>
            {isScanning ? 'Stop camera' : 'Scan with camera'}
          </button>
        )}
        <button type="button" className="ghost" onClick={close}>Close barcode</button>
      </div>
    </div>
  )
}
