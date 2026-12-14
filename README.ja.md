# 🎬 s.cympfh.cc/video

VRChatプレイヤー向けのマルチメディアサービス。動画URL変換、画像ストリーミング、YouTubeサーチ機能を提供します。

## 🚀 使い方

すべての機能は同じエンドポイントを使用します：
```
https://s.cympfh.cc/video?url={URL}
```

### 📹 動画プラットフォーム

**YouTube**
```
https://s.cympfh.cc/video?url=https://www.youtube.com/watch?v=-fRA1CvuPXM
```
注意: VRChatはYouTubeを直接サポートしているため、変換は不要な場合があります。

**Bilibili**
```
https://s.cympfh.cc/video?url=https://www.bilibili.com/video/BV16P4y1M7AR
```
VRChat互換性のためにURLをラップします。

**ニコニコ動画**
```
https://s.cympfh.cc/video?url=https://www.nicovideo.jp/watch/sm45154842
```
VRChat対応フォーマットに変換します。

**X (Twitter)**
```
https://s.cympfh.cc/video?url=https://x.com/pa_draws/status/1849228056537497835
```
VRChat再生のために動画コンテンツをプロキシします。動画が無く画像だけの投稿は、画像のスライドショー（1枚なら静止画）として表示します。

**SoundCloud**
```
https://s.cympfh.cc/video?url=https://soundcloud.com/forss/flickermood
```
公開トラックを映像付きで再生します。トラックのアートワークを中央に置き、16:9 の余白は同じ絵を拡大してぼかしたもので埋めた静止画に、音声を重ねます（アートワークが無いトラックは黒背景）。HLS（h264 + aac）で、最初の数秒がエンコードできた時点で再生が始まるので、VRChat のプレイヤーがタイムアウトしません。APIキーは不要です。プレイリスト・プロフィールは非対応です。

`&effect=` を付けると、アートワークの上に音に合わせて動く演出を重ねます。

| `effect` | 見た目 |
|---|---|
| （なし）、空、`off` | 上のとおりアートワークだけ |
| `wave` | 画面の下に光る虹色の波形（色がゆっくり流れる、アートワークが少し透ける） |
| `spectrum` | 画面の下に光るブロックのバー（左の低音が赤、右の高音が紫、アートワークが少し透ける） |
| `circle` | アートワークを円く切り抜き、まわりを光る虹色の波形の輪が囲む |
| `volume` | 右端に左右の音量メーター（ふだんは緑、大きめで黄、いちばん大きいときだけ赤） |

```
https://s.cympfh.cc/video?url=https://soundcloud.com/forss/flickermood&effect=circle
```
`effect=`（空）と `effect=off`（大文字小文字は問いません）は、`effect` を付けないのと同じです。対応していない名前を渡すと、SoundCloud 以外の URL でも 400 になります。対応している名前でも、SoundCloud 以外と `&audio=1` のときは `effect` を無視します。演出ありでも再生は数秒で始まります。

従来どおり音声だけにしたいときは `&audio=1` を付けます（SoundCloud の HLS 音声ストリームへリダイレクト）。
```
https://s.cympfh.cc/video?url=https://soundcloud.com/forss/flickermood&audio=1
```

**Dropbox**
```
https://s.cympfh.cc/video?url=https://www.dropbox.com/scl/fi/gpossgymiiapbn491lefk/GeoPatterns.mp4?rlkey=uptyd4uv0boay4ltjwsebju3d%26dl=0
```
公開共有されているファイル（`/s/...` と `/scl/fi/...?rlkey=...`）を、ファイル本体を返す `dl.dropboxusercontent.com` へリダイレクトします。Range リクエストに対応しています。`rlkey` は URL に残っている必要があります。音声ファイルも同じように再生でき、画像ファイルは静止画として表示します。フォルダ（`/sh/`、`/scl/fo/`）は非対応です。共有リンクに `&` が含まれる場合は、`url=` に入れるときに `%26` へ（`?` は `%3F` へ）パーセントエンコードしてください。そうしないと、リンクの残りが `/video` の別のクエリパラメータとして読まれます。

**Google Drive**
```
https://s.cympfh.cc/video?url=https://drive.google.com/file/d/1NAcyYvzOOUINBYuFLtCiRMN5Kk61n-or/view?usp=sharing
```
公開共有されているファイル（`/file/d/<id>/view`、`open?id=<id>`、`uc?id=<id>`）を、ファイル本体を Range 対応で返す `drive.usercontent.google.com/download` へリダイレクトします。音声ファイルも同じように再生でき、画像ファイルは静止画として表示します。フォルダと Google ドキュメント形式のファイルは非対応で、公開共有されていないファイルは再生できません。

### 🖼️ 画像

**単一画像:**
```
https://s.cympfh.cc/video?url={IMAGE_URL}
```
画像をライブストリームに変換します。PNG、JPG、JPEG、GIF、WebP形式および画像コンテンツを返すURLをサポートします。

**画像スライドショー:**
```
https://s.cympfh.cc/video?url={IMAGE_URL_1}&url={IMAGE_URL_2}&url={IMAGE_URL_3}&interval={秒数}
```
複数の画像からスライドショーを作成します（2-10枚）。各画像は指定された秒数（デフォルト: 5秒）表示されます。スライドショーはデフォルトで10回ループします。

例:
```
https://s.cympfh.cc/video?url=https://example.com/cat1.jpg&url=https://example.com/cat2.jpg&interval=10
```

**アップロード:** `POST /video/upload`（multipart の `file`）で画像を保存し、同じ形のストリーム URL を `url` で返します。この URL は常に `PUBLIC_BASE_URL` の下になります。未設定時は `https://s.cympfh.cc` です。`Host` や `X-Forwarded-*` は使いません。手元のプレイヤーで再生するときは `PUBLIC_BASE_URL=http://127.0.0.1:8095` のように指定します。

### 🔍 YouTube検索

**検索結果を画像として表示:**
```
https://s.cympfh.cc/video?url=y!cats
```

**動画に直接アクセス:**
```
https://s.cympfh.cc/video?url=y!cats!0    # 最初の結果
https://s.cympfh.cc/video?url=y!cats!1    # 2番目の結果
```

### 🎲 ランダム動画

```
https://s.cympfh.cc/video?url=random
```
厳選されたリストからランダムに動画を返します（1時間ごとに更新）。

### 🔴 ランダムライブ

```
https://s.cympfh.cc/video?url=random-live
```
厳選されたリストからランダムに生放送を返します（1時間ごとに更新）。
