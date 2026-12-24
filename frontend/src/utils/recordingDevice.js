import makeKey from './randomKey';

// This page's recording key (#388). A recording left behind by one device
// or tab can be continued on another ("Continue recording"); the server
// then refuses whatever the first one still sends (chunks, finalize,
// release, its transcription stream) with `session_taken_over`, so two
// devices never record into one session. The key is sent when this page
// starts or continues a recording, and with everything it sends for it.
//
// One key per page load: two tabs are two recorders, and a reloaded tab no
// longer has the recording its previous page made.

export const RECORDING_DEVICE_KEY = makeKey();

// The server's code for a request from a device whose recording another
// device continued.
export const TAKEN_OVER_CODE = 'session_taken_over';
