package app.snipsave;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Brings the floating button back after the phone restarts or Snipsave is updated. */
public class WakeReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent) { FloatService.start(context); }
}
