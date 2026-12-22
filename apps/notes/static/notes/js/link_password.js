/*
 * The password box of a share link's form (`partials/link_password_input.html`): show or hide what is
 * typed, Generate a password and Copy it. The Alpine component `linkPassword`.
 *
 * A generated password is five words picked at random (`crypto.getRandomValues`) from the 256 below:
 * 40 bits, easy to read out over the phone. That is plenty for what this password does: the server
 * checks it and limits the attempts, so it can only be guessed online. It would be too little for a
 * key that encrypts something, which can be guessed offline without limits.
 *
 * Loaded as a classic script (not `defer`) by notes/layout.html, so its `alpine:init` listener exists
 * before Alpine starts.
 */
(function () {
    'use strict';

    // Exactly 256, so one random byte picks one word with no bias.
    const WORDS = (
        'abbey acorn alley almond amber anchor antler apple apron arrow artist aspen atlas attic ' +
        'autumn avenue badge bagel bakery bamboo banjo barley basket beacon beaver bench berry ' +
        'bicycle birch biscuit bishop blanket blossom bonnet border bottle boulder bracket branch ' +
        'bread breeze brick bridge broom bucket butter button cabin cactus camel candle canoe canvas ' +
        'canyon carbon carpet carrot castle cedar cello cherry chimney cinder circle citrus clover ' +
        'cobalt coffee comet cookie copper coral cotton cradle crane crayon cricket crystal curtain ' +
        'cypress dahlia daisy dancer desert diamond dolphin donkey dragon drawer dune eagle easel ' +
        'eclipse ember engine fabric falcon feather fennel ferry fiddle field finch flannel flute ' +
        'forest fossil fountain fox garden garlic garnet gazebo ginger glacier goblet granite grape ' +
        'gravel guitar hamlet hammer harbor hazel heron hickory hollow honey igloo island ivory ' +
        'jacket jasmine jigsaw jungle juniper kettle kitten ladder lagoon lantern lapel laurel lemon ' +
        'lettuce lilac linen lizard lobster locket lotus magnet mango maple marble meadow melon ' +
        'mirror mitten monsoon mosaic mountain muffin mustard napkin needle nickel nutmeg oasis oboe ' +
        'ocean olive onion orange orbit orchard orchid otter oyster paddle panda paper parrot pasture ' +
        'peach peanut pebble pencil pepper piano pickle pigeon pillow pine pirate planet plum pocket ' +
        'pond poppy prairie puzzle quartz quilt rabbit radish raven ribbon river rocket rosemary ' +
        'saddle sail salmon sandal satin scarf sequoia shadow shell silver sketch sparrow spruce ' +
        'squash stable summit sunset tango teapot thistle thunder tiger timber toffee tomato trumpet ' +
        'tulip tundra tunnel turtle umbrella valley vanilla velvet violet violin waffle walnut walrus ' +
        'willow window winter yarrow zebra zipper'
    ).split(' ');
    const WORDS_PER_PASSWORD = 5;

    function newPassword() {
        const bytes = crypto.getRandomValues(new Uint8Array(WORDS_PER_PASSWORD));
        return Array.from(bytes, (byte) => WORDS[byte]).join('-');
    }

    document.addEventListener('alpine:init', function () {
        window.Alpine.data('linkPassword', function () {
            return {
                shown: false,
                copied: false,
                timer: null,

                generate() {
                    this.$refs.password.value = newPassword();
                    this.$refs.password.dispatchEvent(new Event('input', { bubbles: true }));
                    this.shown = true; // the owner has to see it to pass it on
                    this.copied = false;
                },

                async copyPassword() {
                    const box = this.$refs.password;
                    if (!box.value) {
                        box.focus();
                        return;
                    }
                    try {
                        await navigator.clipboard.writeText(box.value);
                    } catch (_) {
                        // Insecure origin or a refused permission: a hidden password box can't be
                        // copied from, so show it and select it.
                        this.shown = true;
                        await this.$nextTick();
                        box.select();
                        if (!document.execCommand('copy')) return;
                    }
                    this.copied = true;
                    clearTimeout(this.timer);
                    this.timer = setTimeout(() => { this.copied = false; }, 2000);
                },
            };
        });
    });
})();
