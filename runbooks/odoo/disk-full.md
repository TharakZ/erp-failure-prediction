# Disk space exhaustion

## Symptoms
app_disk_ratio rising towards 1.0; 'No space left on device' errors; pod eviction; database becoming read-only.

## Likely causes
Growing filestore attachments, logs or temporary export files; unrotated logs; a runaway process writing files.

## Actions
1. Find what is growing: du -sh /var/lib/odoo/* /tmp/* inside the pod.
2. Delete temporary files and rotate logs; move old attachments to object storage.
3. Increase the volume or ephemeral-storage limit if growth is legitimate.
4. Add a disk-usage alert with a forecast so this is caught days, not minutes, ahead.
