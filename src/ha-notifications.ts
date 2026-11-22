import { env } from "./env.js";
import { logger } from "./logger.js";

const module = "HA Notifications";

/**
 * The companion app's Android channel for these alerts. HA being down needs acting on, so
 * Reminders: high importance pops up and reaches the watch; priority high and ttl 0 make FCM
 * deliver at once instead of when the phone leaves Doze. The app creates the channel with
 * this importance on first use, and nothing sent later can change it.
 */
const ANDROID_CHANNEL_DATA = {
  channel:    "Reminders",
  importance: "high",
  priority:   "high",
  ttl:        0,
};

export const sendHaNotification = async (message: string): Promise<boolean> => {
  
  if (!env.HA_TOKEN || !env.HA_NOTIFY_SERVICE) {
    logger.debug(module, "HA_TOKEN or HA_NOTIFY_SERVICE missing, skipping notification");
    return false;
  }
  
  try {
    const response = await fetch(`${env.HA_BASE_URL}/api/services/notify/${env.HA_NOTIFY_SERVICE}`, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${env.HA_TOKEN}`,
        "Content-Type": "application/json"
      },
      body: JSON.stringify({ message, data: ANDROID_CHANNEL_DATA })
    });
    
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    logger.info(module, `Notification sent via ${env.HA_NOTIFY_SERVICE}`);
    return true;
  } catch (error) {
    logger.error(module, "Failed to send HA notification", error);
    return false;
  }
};