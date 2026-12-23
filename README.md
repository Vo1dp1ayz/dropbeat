# Dropbeat

Your YouTube Music playlists, downloaded and kept up to date on your Linux desktop, and sent to your phone for offline listening.

Add a playlist link once. Every evening Dropbeat checks it, downloads new songs with their title, artist, album and a rounded cover, and tells you. Then you send them to your iPhone or Android phone with one click.

![Dropbeat's library with album covers](docs/screenshot-library.png)

<p>
  <img src="docs/screenshot-lyrics.png" alt="Big cover mode with lyrics that scroll along with the song" width="64%">
  <img src="docs/screenshot-equalizer.png" alt="The equalizer with the Rap (Bass) preset" width="34%">
</p>

> Only download music you have the right to download. Downloading from YouTube may go against YouTube's terms in your country.

## What it does

- **Playlists:** add YouTube or YouTube Music playlist links. Dropbeat checks them for new songs whenever you click Sync, or every day if you set up the daily timer (see Setup).
- **Add song:** paste one song link, or search YouTube by the song's name, and pick which playlist it goes into.
- **Looks:** see-through glass like KDE's Konsole and Dolphin, six themes, or any photo as the background. Grid or list view.
- **Player:** shuffle, repeat, a floating mini player, keyboard media keys, and KDE's media controls by the clock.
- **Equalizer:** 10 bands and presets named by genre, like Rap (Bass) and Trap (Deep 808s). Every preset was measured on real songs so none of them distort.
- **Volume leveling:** every song plays at about the same loudness, so you don't keep touching the volume. On by default; switch it off under **⋯**.
- **Crossfade:** songs blend into each other instead of stopping. Pick 2 to 8 seconds under **⋯**.
- **Lyrics and big cover mode:** click the song in the player (or **Lyrics**) for a big cover with lyrics that scroll along with the song. Click a line to jump there.
- **Sleep timer:** the music fades out and stops after 15 minutes to an hour, or at the end of the song.
- **Your stats:** listening time this week, your most played songs and top artists.
- **Works offline:** with no internet, everything you've downloaded still plays, along with the equalizer, leveling, crossfade, stats and sending over home Wi-Fi or USB. An **Offline** badge shows up, and Sync, Add song and new lyrics wait until you're back online. Use **⋯ → Save all lyrics for offline** to keep every song's lyrics on your computer.
- **Find duplicate songs:** spots the same song saved twice and moves extra copies to the Trash.
- **Right-click a song:** play next, edit its info or cover, show it in the folder, send it, or delete it.
- **Drag and drop:** drag songs out of Dropbeat into any folder, chat or web page.
- **Playlist files:** each playlist gets a small `.m3u8` file next to its songs, so phone music apps show it as a real playlist.

## Sending songs to your phone

Click the **▾** next to **Send to iPhone**.

**iPhone** (uses the free [VLC](https://apps.apple.com/app/vlc-media-player/id650377962) app)

- **Over Wi-Fi:** in VLC, open Network and turn on **Sharing via WiFi**. Dropbeat asks for the address VLC shows, the first time.
- **USB cable:** plug in the phone, unlock it, and tap **Trust** the first time.
- **Auto-send** (off by default): when it's on, new songs go to VLC by themselves whenever VLC's Wi-Fi sharing is open.

**Android** (untested: the author only has an iPhone, so please report what works)

- **USB cable:** plug in the phone and pick **File transfer** in the USB notification. Songs go into `Music/<playlist>/` on the phone.
- **VLC for Android over Wi-Fi:** in VLC, open More, then **Remote access**. Dropbeat opens that page in your browser. Type the code from the phone, then drag songs from Dropbeat onto the page.
- **Syncthing** (fully automatic): keeps your Music folder and a folder on your phone the same, over Wi-Fi. Dropbeat shows the steps.

**Any phone**

- **KDE Connect:** pair your phone in the KDE Connect app. On iPhone, songs land in the Files app. On Android, they land in Downloads.
- **QR code:** scan it with your phone's camera to get a download page on your Wi-Fi. Tap one song, or **Download all** to get a whole playlist as a zip. The page stops working when you close the QR window.

### Best free music players for Android

- **[VLC](https://play.google.com/store/apps/details?id=org.videolan.vlc):** plays everything, no ads.
- **[Musicolet](https://play.google.com/store/apps/details?id=in.krosbits.musicolet):** made for offline music, works without internet, no ads.

**Getting covers and playlists to show up:** Dropbeat puts the cover, title, artist and album inside each song file, so most players pick them up on their own. For playlists, copy the playlist's `.m3u8` file into the same folder as its songs (USB and **Download all** do this for you), then let the player rescan your music. In Musicolet, that's Settings, then **Scan for new songs**. Each song's genre is set to its playlist name, so a player's **Genres** tab groups them too.

**Phone low on space?** Click **⋯**, then **Song quality**, and pick a smaller size. This changes new downloads only.

## Setup

You need Linux (made on KDE Plasma), Python 3.11 or newer, [ffmpeg](https://ffmpeg.org), and [deno](https://deno.com) (YouTube needs it).

```
git clone https://github.com/Vo1dp1ayz/dropbeat
cd dropbeat
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m dropbeat
```

For **Send with USB cable** to an iPhone, also run `.venv/bin/pip install -r requirements-iphone-usb.txt`.

To download new songs every day without opening the window, run `.venv/bin/python -m dropbeat --sync` from a daily timer.

## Your data stays on your computer

Your settings, playlist links and phone address are kept in `~/.config/dropbeat`, not in this folder. Songs go to `~/Music`. Nothing is sent anywhere except YouTube (to download songs), your own phone, a quick connection check to youtube.com and lrclib.net (to know if you're offline), and [LRCLIB](https://lrclib.net) when you open the lyrics or click Save all lyrics for offline (only the song's title, artist, album and length, to find its lyrics). Listening stats stay on your computer.

## License

MIT
