"""The encryption of encrypted notes (`notes/js/note_crypto.js`, issue #468).

The real file is run by Node, whose WebCrypto is the browsers' API, and checked against fixed vectors
and against `crypto_reference`, the same format implemented again in Python. Node is on GitHub's
runners; without it these tests are skipped on a developer's machine and fail in CI. The Playwright
`tests_e2e/test_secure_pages.py` runs the vectors in a real browser too.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag

from . import crypto_reference as reference

MODULE = Path(__file__).parents[1] / 'static' / 'notes' / 'js' / 'note_crypto.js'
VECTORS = json.loads(reference.VECTORS.read_text())


def run_node(body: str, data: object = None):
    """Run `body` (an async function's, with `C` = NoteCrypto, `data` and the helper `fails`) after
    loading the module, and return what it returns."""
    node = shutil.which('node')
    if node is None:
        if os.environ.get('CI'):
            pytest.fail('Node is needed to test note_crypto.js, and CI has to test it.')
        pytest.skip('Node is not installed')
    script = f"""
        require({json.dumps(str(MODULE))});
        const C = globalThis.NoteCrypto;
        const data = JSON.parse(require('fs').readFileSync(0, 'utf8'));
        const fails = async (promise) => {{
            try {{ await promise; return null; }} catch (error) {{ return error.name; }}
        }};
        (async () => {{ {body} }})().then((result) => console.log(JSON.stringify(result)));
    """
    done = subprocess.run(
        [node, '-e', script], input=json.dumps(data), capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


class TestTheReference:
    def test_the_vectors_are_what_version_1_makes(self):
        # If this fails the format changed: notes already encrypted could no longer be opened.
        assert reference.make_vectors() == VECTORS

    def test_it_opens_its_own_vectors_and_nothing_else(self):
        for vector in VECTORS[:2]:
            key = reference.unwrap(vector['wrapped'], vector['password'])
            assert reference.b64(key) == vector['note_key']
            assert reference.decrypt_text(key, vector['encrypted']) == vector['text']
        with pytest.raises(InvalidTag):
            reference.unwrap(VECTORS[0]['wrapped'], 'another password')


class TestTheModule:
    def test_it_opens_every_vector(self):
        opened = run_node(
            """
            const out = [];
            for (const v of data) {
                const derived = await C.derive(v.password, v.wrapped.kdf);
                const key = await C.unwrap(v.wrapped, derived);
                const raw = new Uint8Array(await crypto.subtle.exportKey('raw', key));
                out.push([Buffer.from(raw).toString('base64url'), derived.accessToken,
                          await C.decryptText(key, v.encrypted)]);
            }
            return out;
            """,
            VECTORS,
        )
        assert opened == [[v['note_key'], v['access_token'], v['text']] for v in VECTORS]

    def test_what_it_writes_the_reference_reads(self):
        texts = [
            '',
            'a secret',
            'x' * 255,
            'x' * 256,
            'linha\r\ncaf\u00e9 \U0001f511',
            'y' * 50_000,
        ]
        made = run_node(
            """
            const key = await C.newNoteKey();
            const {wrapped, accessToken} = await C.protect(key, data.password);
            const encrypted = await Promise.all(data.texts.map((t) => C.encryptText(key, t)));
            return {wrapped, accessToken, encrypted};
            """,
            {'password': 'maple-anchor-velvet', 'texts': texts},
        )
        assert made['wrapped']['kdf']['iterations'] == 600_000
        assert len(reference.unb64(made['wrapped']['kdf']['salt'])) == 16
        assert (
            reference.derive('maple-anchor-velvet', made['wrapped']['kdf'])[1]
            == (made['accessToken'])
        )
        key = reference.unwrap(made['wrapped'], 'maple-anchor-velvet')
        assert [reference.decrypt_text(key, item) for item in made['encrypted']] == texts

    def test_nothing_is_ever_encrypted_the_same_way_twice(self):
        made = run_node(
            """
            const key = await C.newNoteKey();
            const texts = await Promise.all(Array.from({length: 50}, () => C.encryptText(key, 'same')));
            const [a, b] = await Promise.all([C.protect(key, 'same'), C.protect(key, 'same')]);
            return {ivs: texts.map((t) => t.iv), cts: texts.map((t) => t.ct),
                    salts: [a, b].map((p) => p.wrapped.kdf.salt), ivsOfKeys: [a, b].map((p) => p.wrapped.iv),
                    tokens: [a.accessToken, b.accessToken]};
            """
        )
        for values in made.values():
            assert len(set(values)) == len(values)

    def test_the_length_of_a_short_secret_does_not_show(self):
        lengths = run_node(
            """
            const key = await C.newNoteKey();
            const texts = ['', 'pin 1', 'x'.repeat(200), 'x'.repeat(256)];
            return Promise.all(texts.map(async (t) => (await C.encryptText(key, t)).ct.length));
            """
        )
        assert lengths[0] == lengths[1] == lengths[2] < lengths[3]

    def test_an_accented_password_typed_on_another_system_is_the_same(self):
        opened = run_node(
            """
            const key = await C.newNoteKey();
            const {wrapped} = await C.protect(key, 'caf\\u00e9');
            return fails(C.open(wrapped, 'cafe\\u0301'));
            """
        )
        assert opened is None

    def test_two_passwords_open_one_note_and_changing_one_keeps_the_text(self):
        result = run_node(
            """
            const key = await C.newNoteKey();
            const stored = await C.encryptText(key, 'shared secret');
            const owner = (await C.protect(key, 'owner password')).wrapped;
            const link = (await C.protect(key, 'link password')).wrapped;
            const reopened = await C.open(owner, 'owner password');
            const changed = (await C.protect(reopened, 'a new password')).wrapped;
            return {
                link: await C.decryptText(await C.open(link, 'link password'), stored),
                changed: await C.decryptText(await C.open(changed, 'a new password'), stored),
                old: await fails(C.open(changed, 'owner password')),
                crossed: await fails(C.open(link, 'owner password')),
            };
            """
        )
        assert result == {
            'link': 'shared secret',
            'changed': 'shared secret',
            'old': 'WrongPassword',
            'crossed': 'WrongPassword',
        }

    def test_the_wrapping_key_can_never_be_read_out(self):
        assert run_node(
            """
            const derived = await C.derive('some password', C.newParameters());
            return [derived.wrappingKey.extractable, derived.wrappingKey.usages.sort()];
            """
        ) == [False, ['unwrapKey', 'wrapKey']]

    def test_anything_changed_is_refused(self):
        result = run_node(
            """
            const v = data;
            const flip = (text, at) => {
                const bytes = Buffer.from(text, 'base64url');
                bytes[at < 0 ? bytes.length + at : at] ^= 1;
                return bytes.toString('base64url');
            };
            const key = await C.open(v.wrapped, v.password);
            const text = (change) => fails(C.decryptText(key, {...v.encrypted, ...change}));
            const wrapped = (change) => fails(C.open({...v.wrapped, ...change}, v.password));
            const kdf = (change) => wrapped({kdf: {...v.wrapped.kdf, ...change}});
            return {
                'text: first byte': await text({ct: flip(v.encrypted.ct, 0)}),
                'text: tag': await text({ct: flip(v.encrypted.ct, -1)}),
                'text: iv': await text({iv: flip(v.encrypted.iv, 0)}),
                'text: cut': await text({ct: v.encrypted.ct.slice(0, 40)}),
                'text: a key in its place': await text({iv: v.wrapped.iv, ct: v.wrapped.ct}),
                'text: not base64url': await text({ct: 'a+b/=='}),
                'text: missing': await fails(C.decryptText(key, null)),
                'text: another algorithm': await text({alg: 'none'}),
                'text: version 0': await text({v: 0}),
                'text: a newer version': await text({v: 2}),
                'key: ciphertext': await wrapped({ct: flip(v.wrapped.ct, 3)}),
                'key: short': await wrapped({ct: v.wrapped.ct.slice(0, 30)}),
                'key: more rounds': await kdf({iterations: v.wrapped.kdf.iterations + 1}),
                'key: too few rounds': await kdf({iterations: 1000}),
                'key: absurd rounds': await kdf({iterations: 1e12}),
                'key: rounds as text': await kdf({iterations: '600000'}),
                'key: another salt': await kdf({salt: flip(v.wrapped.kdf.salt, 0)}),
                'key: short salt': await kdf({salt: 'AAAA'}),
                'key: another function': await kdf({kdf: 'MD5'}),
                'key: no parameters': await wrapped({kdf: undefined}),
            };
            """,
            VECTORS[0],
        )
        wrong = {'key: ciphertext', 'key: more rounds', 'key: another salt'}
        assert result == {
            name: 'Unsupported'
            if name == 'text: a newer version'
            else 'WrongPassword'
            if name in wrong
            else 'Damaged'
            for name in result
        }

    def test_weak_parameters_never_reach_the_password(self):
        # `derive` is what a visitor's page calls with parameters the server sent, before any key.
        assert run_node(
            """
            const p = C.newParameters();
            return [await fails(C.derive('x', {...p, iterations: 599999})), await fails(C.derive('x', null))];
            """
        ) == ['Damaged', 'Damaged']

    def test_without_webcrypto_it_says_so(self):
        assert (
            run_node(
                """
                Object.defineProperty(globalThis, 'crypto', {value: {}, configurable: true});
                return fails((async () => C.newNoteKey())());
                """
            )
            == 'Unsupported'
        )
