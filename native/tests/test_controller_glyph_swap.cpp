// SPDX-License-Identifier: GPL-3.0-or-later
#include "../controller_glyph_swap.hpp"
#include <cstring>
#include <stdexcept>
#include <vector>
int main() {
    auto check=[](bool ok){if(!ok)throw std::runtime_error("controller glyph swap contract");};
    using namespace ControllerGlyphSwap;
    // One 128-byte texture in three styles.
    std::vector<unsigned char> file{'S','K','Y','G','L','Y','F','1',1,0,0,0,128,0,0,0};
    for(int style=0;style<3;++style)for(int i=0;i<128;++i)file.push_back(static_cast<unsigned char>(style*50+i));
    Table table;check(table.load(file));check(table.size()==1);
    std::vector<unsigned char> memory(file.begin()+16+128,file.begin()+16+256); // the Xbox copy
    memory.resize(200,7); // an image larger than the texture
    std::size_t texture=99;check(table.match(memory.data(),memory.size(),texture)==xbox&&texture==0);
    check(table.match(memory.data(),100,texture)==-1); // too small to hold it
    memory[100]^=1;check(table.match(memory.data(),memory.size(),texture)==-1); // not all of it
    // Malformed files are refused.
    auto bad=file;bad.pop_back();check(!table.load(bad)&&table.empty());
    bad=file;bad[7]='2';check(!table.load(bad));
    bad=file;bad.push_back(0);check(!table.load(bad));
    bad=file;bad[12]=8;check(!table.load(bad)); // shorter than the match key
    // Styles: the setting wins; Automatic follows player 1, a standard pad is Xbox,
    // and no controller keeps what is shown.
    check(wanted(1,2,xbox)==playstation&&wanted(3,1,xbox)==nintendo&&wanted(2,0,playstation)==xbox);
    check(wanted(0,1,xbox)==playstation&&wanted(0,2,playstation)==xbox&&wanted(0,3,xbox)==nintendo);
    check(wanted(0,4,nintendo)==xbox&&wanted(0,0,nintendo)==nintendo);
    check(!std::strcmp(name(nintendo),"nintendo"));
}
