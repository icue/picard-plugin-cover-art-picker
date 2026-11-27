import struct
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sources


def fake_png(w, h, pad=0):
    return b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', w, h) + b'\x00' * (12 + pad)


def fake_jpeg(w, h, pad=0):
    # Minimal SOI + SOF0 segment + EOI
    sof0 = b'\xff\xc0' + struct.pack('>HBHH', 11, 8, h, w) + b'\x03\x01\x11\x00'
    return b'\xff\xd8' + sof0 + (b'\x00' * pad) + b'\xff\xd9'


class SourceTests(unittest.TestCase):
    def test_apple_rank_and_url(self):
        p = {'results': [
            {'collectionName': '八度空间', 'artistName': '其他', 'artworkUrl100': 'https://is1-ssl.mzstatic.com/a/100x100bb.jpg'},
            {'collectionName': '八度空间', 'artistName': '周杰伦', 'artworkUrl100': 'https://is1-ssl.mzstatic.com/b/100x100bb.jpg'},
            {'collectionName': '八度空间', 'artistName': '周杰伦', 'artworkUrl100': 'https://mzstatic.com.evil.example/b/100x100bb.jpg'}]}
        r = sources.apple_candidates(p, '八度空间', '周杰伦')
        self.assertEqual(len(r), 2)
        self.assertTrue(r[0][0].endswith('/b/3000x3000bb.jpg'))

    def test_apple_multi_store_order_dedup_and_partial_failure(self):
        p_us = {'results': [
            {'collectionName': 'Capricorn', 'artistName': 'Jay Chou', 'artworkUrl100': 'https://is1-ssl.mzstatic.com/image/thumb/shared/100x100bb.jpg'},
        ]}
        p_cn = {'results': [
            {'collectionName': '魔杰座', 'artistName': '周杰伦', 'artworkUrl100': 'https://is2-ssl.mzstatic.com/image/thumb/shared/100x100bb.jpg'},
            {'collectionName': '魔杰座', 'artistName': '周杰伦', 'artworkUrl100': 'https://is3-ssl.mzstatic.com/image/thumb/cn_alt/100x100bb.jpg'},
        ]}
        p_jp = {'results': [
            {'collectionName': '魔杰座', 'artistName': '周杰倫', 'artworkUrl100': 'https://is4-ssl.mzstatic.com/image/thumb/shared/100x100bb.jpg'},
        ]}
        with patch.object(sources, 'get_json', side_effect=[p_us, p_cn, RuntimeError('TW timeout'), p_jp]) as m:
            r = sources.search_apple('魔杰座', '周杰伦')
            called_countries = [call.args[0].split('country=')[1].split('&')[0] for call in m.call_args_list]
            self.assertEqual(called_countries, ['US', 'CN', 'TW', 'JP'])
            # Shared artwork across is1/is2/is4 deduplicated into 1 item with combined store tags
            self.assertEqual(len(r), 2)
            labels = [lbl for _, lbl in r]
            self.assertTrue(any('[US/CN/JP]' in lbl for lbl in labels))
            self.assertTrue(any('[CN]' in lbl for lbl in labels))

    def test_apple_multi_store_all_fail_raises(self):
        with patch.object(sources, 'get_json', side_effect=RuntimeError('429')):
            with self.assertRaises(ValueError):
                sources.search_apple('魔杰座', '周杰伦')

    def test_netease_album(self):
        p = {'code': 200, 'result': {'albums': [
            {'name': '八度空间', 'artist': {'name': '周杰伦'}, 'picUrl': 'http://p1.music.126.net/a.jpg'},
            {'name': 'other', 'artists': [{'name': 'other'}], 'blurPicUrl': 'https://p2.music.126.net/b.jpg'}]}}
        r = sources.netease_candidates(p, '八度空间', '周杰伦')
        self.assertEqual(r[0], ('https://p1.music.126.net/a.jpg', '周杰伦 — 八度空间'))
        self.assertEqual(len(r), 2)

    def test_netease_detail_fallback(self):
        p = {'code': 200, 'result': {'albums': [{'id': 123, 'name': '八度空间', 'artist': {'name': '周杰伦'}}]}}
        with patch.object(sources, 'get_json', side_effect=[p, {'album': {'picUrl': 'https://p1.music.126.net/a.jpg'}}]) as m:
            self.assertEqual(len(sources.search_netease('八度空间', '周杰伦')), 1)
            self.assertIn('/api/album/123', m.call_args.args[0])

    def test_qq_candidates_and_t0_fallback(self):
        t8 = {'code': 0, 'data': {'album': {'list': [
            {'albumMID': '001abc', 'albumName': 'Other', 'singerName': 'Someone', 'albumPic': 'http://y.gtimg.cn/music/photo_new/T002R150x150M000001abc_1.jpg'},
        ]}}}
        t0 = {'code': 0, 'data': {'song': {'list': [
            {'album': {'mid': '002xyz', 'pmid': '002xyz_2', 'name': '瞬間的シックスセンス'},
             'singer': [{'name': '爱缪', 'title': '爱缪 (あいみょん)'}]},
        ]}}}
        with patch.object(sources, 'get_json', side_effect=[t8, t0]) as m:
            r = sources.search_qq('瞬間的シックスセンス', 'あいみょん')
            self.assertEqual(m.call_count, 2)
            self.assertEqual(r[0][0], 'https://y.gtimg.cn/music/photo_new/T002M000002xyz_2.jpg')
            self.assertIn('瞬間的シックスセンス', r[0][1])

    def test_qq_rejects_unsafe_tail(self):
        p = {'code': 0, 'data': {'album': {'list': [
            {'albumMID': 'bad', 'albumName': 'Album', 'singerName': 'Artist', 'albumPic': 'https://y.gtimg.cn/music/photo_new/T002R150x150M000../../evil.jpg'},
        ]}}}
        self.assertEqual(sources.qq_candidates(p, 'Album', 'Artist'), [])

    def test_deezer_candidates_and_filters(self):
        p = {'data': [
            {'title': 'Vespertine', 'record_type': 'album', 'md5_image': '0123456789abcdef0123456789abcdef', 'artist': {'name': 'Björk'}},
            {'title': 'Empty', 'record_type': 'album', 'md5_image': 'd41d8cd98f00b204e9800998ecf8427e', 'artist': {'name': 'Björk'}},
            {'title': 'BadMd5', 'record_type': 'album', 'md5_image': '../evil', 'artist': {'name': 'Björk'}},
        ]}
        r = sources.deezer_candidates(p, 'Vespertine', 'Bjork')
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0][0], 'https://cdn-images.dzcdn.net/images/cover/0123456789abcdef0123456789abcdef/1920x1920-000000-100-0-0.jpg')

    def test_deezer_artist_fallback(self):
        empty = {'data': []}
        artists = {'data': [{'id': 99, 'name': 'Sodagreen', 'nb_album': 10}]}
        albums = {'data': [{'title': '无与伦比的美丽', 'record_type': 'album', 'md5_image': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'}]}
        with patch.object(sources, 'get_json', side_effect=[empty, empty, artists, albums]):
            r = sources.search_deezer('无与伦比的美丽', '苏打绿')
            self.assertEqual(len(r), 1)
            self.assertIn('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', r[0][0])

    def test_deezer_api_error(self):
        with self.assertRaises(ValueError):
            sources.deezer_candidates({'error': {'code': 4, 'message': 'Quota limit exceeded'}}, 'a', 'b')

    def test_bandcamp_candidates_and_fallback(self):
        p = {'results': [
            {'type': 'b', 'name': 'Band', 'art_id': 111},
            {'type': 'a', 'name': 'Hollow Knight', 'band_name': 'Random Cover Guy', 'art_id': 444},
            {'type': 'a', 'name': 'Hollow Knight (Original Soundtrack)', 'band_name': 'Christopher Larkin', 'art_id': 555},
            {'type': 't', 'album_name': 'Hollow Knight (Original Soundtrack)', 'band_name': 'Christopher Larkin', 'art_id': 666},
        ]}
        r = sources.bandcamp_candidates(p, 'Hollow Knight', 'Christopher Larkin')
        self.assertEqual(len(r), 3)
        self.assertEqual(r[0][0], 'https://f4.bcbits.com/img/a555_0.jpg')
        self.assertEqual(r[1][0], 'https://f4.bcbits.com/img/a666_0.jpg')
        self.assertEqual(r[2][0], 'https://f4.bcbits.com/img/a444_0.jpg')

    def test_fetch_cover_deezer_adaptive_upgrade(self):
        url = 'https://cdn-images.dzcdn.net/images/cover/0123456789abcdef0123456789abcdef/1920x1920-000000-100-0-0.jpg'
        # Simulate Deezer silent downgrade: 1920 -> 1200, 1500 -> 1200, 1400 -> genuine 1400!
        with patch.object(sources, 'fetch', side_effect=[fake_jpeg(1200, 1200), fake_jpeg(1200, 1200), fake_jpeg(1400, 1400)]) as m:
            final_url, data = sources.fetch_cover(url, sources.DEEZER_HOSTS)
            self.assertEqual(m.call_count, 3)
            self.assertIn('/1400x1400-000000-100-0-0.jpg', final_url)
            self.assertEqual(sources.image_dimensions(data), (1400, 1400))

    def test_fetch_cover_deezer_1920_stops_early(self):
        url = 'https://cdn-images.dzcdn.net/images/cover/0123456789abcdef0123456789abcdef/1920x1920-000000-100-0-0.jpg'
        with patch.object(sources, 'fetch', side_effect=[fake_jpeg(1920, 1920)]) as m:
            final_url, data = sources.fetch_cover(url, sources.DEEZER_HOSTS)
            self.assertEqual(m.call_count, 1)
            self.assertEqual(final_url, url)
            self.assertEqual(sources.image_dimensions(data), (1920, 1920))

    def test_fetch_cover_qq_and_bandcamp_fallbacks(self):
        qq_url = 'https://y.gtimg.cn/music/photo_new/T002M000abc.jpg'
        with patch.object(sources, 'fetch', side_effect=[ValueError('Response exceeds size limit'), fake_jpeg(1500, 1500)]):
            final_url, data = sources.fetch_cover(qq_url, sources.QQ_HOSTS)
            self.assertIn('T002R1500x1500M000abc.jpg', final_url)
            self.assertEqual(sources.image_dimensions(data), (1500, 1500))

        bc_url = 'https://f4.bcbits.com/img/a12345_0.jpg'
        with patch.object(sources, 'fetch', side_effect=[ValueError('Response exceeds size limit'), fake_jpeg(1200, 1200)]):
            final_url, data = sources.fetch_cover(bc_url, sources.BANDCAMP_HOSTS)
            self.assertEqual(final_url, 'https://f4.bcbits.com/img/a12345_10.jpg')
            self.assertEqual(sources.image_dimensions(data), (1200, 1200))

    def test_image_dimensions_and_candidate_sort_key(self):
        self.assertEqual(sources.image_dimensions(fake_png(3000, 3000)), (3000, 3000))
        self.assertEqual(sources.image_dimensions(fake_jpeg(1400, 1400)), (1400, 1400))

        items = [
            ('small', 600, 600, 50_000, 0),
            ('rect_same_area', 1600, 900, 200_000, 1),
            ('sq_same_area_small_bytes', 1200, 1200, 150_000, 2),
            ('sq_same_area_big_bytes', 1200, 1200, 400_000, 3),
            ('max_3k', 3000, 3000, 900_000, 4),
            ('mid_1920', 1920, 1920, 600_000, 5),
        ]
        ordered = [x[0] for x in sorted(items, key=lambda x: sources.candidate_sort_key(x[1], x[2], x[3], x[4]))]
        self.assertEqual(ordered, [
            'max_3k',
            'mid_1920',
            'sq_same_area_big_bytes',
            'sq_same_area_small_bytes',
            'rect_same_area',
            'small',
        ])

    def test_invalid_urls(self):
        for url in [
            'http://example.com/a', 'file:///etc/passwd', 'https://127.0.0.1/a',
            'https://192.168.0.1', 'https://[::1]/a', 'https://user:pass@example.com/a',
            'https://example.com:8443', 'https://localhost/a',
        ]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                sources.checked_url(url)

    def test_host_allowlist(self):
        self.assertEqual(sources.checked_url('https://p1.music.126.net/a', sources.NETEASE_HOSTS), 'https://p1.music.126.net/a')
        self.assertEqual(sources.checked_url('https://y.gtimg.cn/music/photo_new/T002M000a.jpg', sources.QQ_HOSTS), 'https://y.gtimg.cn/music/photo_new/T002M000a.jpg')
        self.assertEqual(sources.checked_url('https://cdn-images.dzcdn.net/images/cover/a/1920x1920-000000-100-0-0.jpg', sources.DEEZER_HOSTS), 'https://cdn-images.dzcdn.net/images/cover/a/1920x1920-000000-100-0-0.jpg')
        self.assertEqual(sources.checked_url('https://f4.bcbits.com/img/a123_0.jpg', sources.BANDCAMP_HOSTS), 'https://f4.bcbits.com/img/a123_0.jpg')
        for bad, hosts in (
            ('https://music.126.net.evil.com/a', sources.NETEASE_HOSTS),
            ('https://y.gtimg.cn.evil.com/a', sources.QQ_HOSTS),
            ('https://dzcdn.net.evil.com/a', sources.DEEZER_HOSTS),
            ('https://bcbits.com.evil.com/a', sources.BANDCAMP_HOSTS),
        ):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                sources.checked_url(bad, hosts)

    def test_private_dns(self):
        with patch.object(sources.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('10.1.2.3', 443))]):
            with self.assertRaises(ValueError):
                sources.checked_url('https://example.com/', resolve=True)

    def test_dedup(self):
        self.assertEqual(sources.unique_ranked([(1, 'a', 'low'), (3, 'a', 'high'), (2, 'b', 'other')], 1), [('a', 'high')])

    def test_netease_api_error(self):
        with self.assertRaises(ValueError):
            sources.netease_candidates({'code': 403}, 'a', 'b')

    def test_picker_dialog_resolution_sorting_and_dedup(self):
        import importlib.util
        import types

        class _Signal:
            def connect(self, fn):
                pass

        class _FakeItem:
            def __init__(self, icon, text):
                self._text = text
                self._data = {}
                self._tooltip = ''

            def setData(self, role, value):
                self._data[role] = value

            def data(self, role):
                return self._data.get(role)

            def setText(self, text):
                self._text = text

            def text(self):
                return self._text

            def setToolTip(self, tip):
                self._tooltip = tip

        class _FakeListWidget:
            def __init__(self):
                self._items = []
                self.layout_calls = 0

            def count(self):
                return len(self._items)

            def item(self, row):
                return self._items[row]

            def insertItem(self, row, item):
                self._items.insert(row, item)

            def doItemsLayout(self):
                self.layout_calls += 1

        fake_qtcore = types.SimpleNamespace(
            Qt=types.SimpleNamespace(
                ItemDataRole=types.SimpleNamespace(UserRole=256),
                AspectRatioMode=types.SimpleNamespace(KeepAspectRatio=1),
                AlignmentFlag=types.SimpleNamespace(AlignCenter=1),
                TextFormat=types.SimpleNamespace(PlainText=0),
            ),
            QSize=lambda w, h: (w, h),
        )
        fake_qtgui = types.SimpleNamespace(QIcon=lambda pix: pix)
        fake_qtwidgets = types.SimpleNamespace(
            QDialog=object,
            QListWidgetItem=_FakeItem,
        )
        fake_pyqt6 = types.ModuleType('PyQt6')
        fake_pyqt6.QtCore = fake_qtcore
        fake_pyqt6.QtGui = fake_qtgui
        fake_pyqt6.QtWidgets = fake_qtwidgets

        fake_picard = types.ModuleType('picard')
        fake_plugin3 = types.ModuleType('picard.plugin3')
        fake_api = types.ModuleType('picard.plugin3.api')
        fake_api.BaseAction = object
        fake_api.CoverArtImage = object
        fake_api.CoverArtProvider = types.SimpleNamespace(QueueState=types.SimpleNamespace(WAIT=1))
        fake_api.t_ = lambda k, d: d
        fake_coverart = types.ModuleType('picard.coverart')
        fake_providers = types.ModuleType('picard.coverart.providers')
        fake_providers.cover_art_providers = lambda: []
        fake_setters = types.ModuleType('picard.coverart.setters')
        fake_setters.CoverArtSetter = object
        fake_setters.CoverArtSetterMode = types.SimpleNamespace(REPLACE=1)

        stubs = {
            'PyQt6': fake_pyqt6,
            'PyQt6.QtCore': fake_qtcore,
            'PyQt6.QtGui': fake_qtgui,
            'PyQt6.QtWidgets': fake_qtwidgets,
            'picard': fake_picard,
            'picard.plugin3': fake_plugin3,
            'picard.plugin3.api': fake_api,
            'picard.coverart': fake_coverart,
            'picard.coverart.providers': fake_providers,
            'picard.coverart.setters': fake_setters,
        }
        pkg_root = Path(__file__).resolve().parents[1]
        with patch.dict(sys.modules, stubs):
            spec = importlib.util.spec_from_file_location(
                'picard_cover_art_picker_testpkg',
                pkg_root / '__init__.py',
                submodule_search_locations=[str(pkg_root)],
            )
            mod = importlib.util.module_from_spec(spec)
            sys.modules['picard_cover_art_picker_testpkg'] = mod
            try:
                spec.loader.exec_module(mod)
                dlg = object.__new__(mod.PickerDialog)
                dlg.candidates = []
                dlg.by_hash = {}
                dlg.total_bytes = 0
                dlg.counts = {}
                dlg.errors = {}
                dlg.list = _FakeListWidget()

                def fake_inspect(data, edge=220):
                    w, h = sources.image_dimensions(data)
                    return w, h, f'pix-{w}x{h}'

                with patch.object(mod, 'inspect_image', side_effect=fake_inspect):
                    img_600 = fake_png(600, 600, pad=10)
                    img_1920 = fake_png(1920, 1920, pad=20)
                    img_1400 = fake_png(1400, 1400, pad=30)
                    img_3000 = fake_png(3000, 3000, pad=40)
                    dlg.add_candidate('Current / 当前', 'existing', '', img_600)
                    dlg.add_candidate('Deezer', 'dz', 'https://cdn-images.dzcdn.net/a', img_1400)
                    dlg.add_candidate('QQ Music / QQ音乐', 'qq', 'https://y.gtimg.cn/a', img_3000)
                    dlg.add_candidate('Bandcamp', 'bc', 'https://f4.bcbits.com/a', img_1920)
                    # Duplicate hash should merge sources without changing order
                    dlg.add_candidate('Apple Music', 'am', 'https://is1-ssl.mzstatic.com/a', img_3000)

                ordered_dims = []
                ordered_sources = []
                for row in range(dlg.list.count()):
                    it = dlg.list.item(row)
                    cand = dlg.candidates[it.data(256)]
                    ordered_dims.append((cand.width, cand.height))
                    ordered_sources.append(cand.source)

                self.assertEqual(ordered_dims, [(3000, 3000), (1920, 1920), (1400, 1400), (600, 600)])
                self.assertEqual(ordered_sources[0], 'QQ Music / QQ音乐 | Apple Music')
                self.assertEqual(dlg.list.layout_calls, 4)
            finally:
                sys.modules.pop('picard_cover_art_picker_testpkg', None)
                sys.modules.pop('picard_cover_art_picker_testpkg.sources', None)


if __name__ == '__main__':
    unittest.main()
