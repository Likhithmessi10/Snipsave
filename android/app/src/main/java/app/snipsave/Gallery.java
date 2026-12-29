package app.snipsave;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Environment;
import android.provider.MediaStore;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

/** Puts finished files where the phone's own apps look for them. */
final class Gallery {
    static final class Saved {
        final String uri, mime, place, name;
        final long size;
        Saved(String uri, String mime, String place, String name, long size) {
            this.uri = uri; this.mime = mime; this.place = place; this.name = name; this.size = size;
        }
    }

    private Gallery() {}

    static Saved save(Context context, String name, InputStream source) throws IOException {
        String extension = name.substring(name.lastIndexOf('.') + 1).toLowerCase();
        String mime, folder;
        Uri collection;
        switch (extension) {
            case "mp4": case "webm": case "mkv":
                mime = extension.equals("mkv") ? "video/x-matroska" : "video/" + extension;
                folder = Environment.DIRECTORY_MOVIES;
                collection = MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY);
                break;
            case "mp3":
                mime = "audio/mpeg";
                folder = Environment.DIRECTORY_MUSIC;
                collection = MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY);
                break;
            case "jpg": case "jpeg": case "png": case "webp": case "heic":
                mime = "image/" + (extension.equals("jpg") ? "jpeg" : extension);
                folder = Environment.DIRECTORY_PICTURES;
                collection = MediaStore.Images.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY);
                break;
            default:
                mime = "application/octet-stream";
                folder = Environment.DIRECTORY_DOWNLOADS;
                collection = MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY);
        }
        String place = folder + "/Snipsave";
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
        values.put(MediaStore.MediaColumns.MIME_TYPE, mime);
        values.put(MediaStore.MediaColumns.RELATIVE_PATH, place);
        values.put(MediaStore.MediaColumns.IS_PENDING, 1);
        ContentResolver resolver = context.getContentResolver();
        Uri uri = resolver.insert(collection, values);
        if (uri == null) throw new IOException("No storage available");
        long size = 0;
        try (OutputStream out = resolver.openOutputStream(uri)) {
            if (out == null) throw new IOException("No storage available");
            byte[] buffer = new byte[256 * 1024];
            int count;
            while ((count = source.read(buffer)) > 0) { out.write(buffer, 0, count); size += count; }
        } catch (IOException | RuntimeException failed) {
            resolver.delete(uri, null, null);   // never leave half a file behind
            throw failed;
        }
        values.clear();
        values.put(MediaStore.MediaColumns.IS_PENDING, 0);
        resolver.update(uri, values, null, null);
        return new Saved(uri.toString(), mime, place, name, size);
    }
}
