<?php
if ( ! defined( 'ABSPATH' ) ) { exit; }
// Язык проверяется по исходным строкам БД: WCML может переводить значения при чтении.
function rf_import_raw_term( $taxonomy, $field, $value ) {
    global $wpdb;
    if ( ! in_array( $field, array( 'term_id', 'slug' ), true ) ) { return null; }
    $where = $field === 'term_id' ? 't.term_id=%d' : 't.slug=%s';
    $rows = $wpdb->get_results( $wpdb->prepare( "SELECT t.term_id,t.name,t.slug,tt.term_taxonomy_id,tt.taxonomy,i.language_code AS lang,i.trid FROM {$wpdb->terms} t JOIN {$wpdb->term_taxonomy} tt USING(term_id) LEFT JOIN {$wpdb->prefix}icl_translations i ON i.element_id=tt.term_taxonomy_id AND i.element_type=CONCAT('tax_',tt.taxonomy) WHERE tt.taxonomy=%s AND {$where}", $taxonomy, $value ), ARRAY_A );
    return count( $rows ) === 1 ? $rows[0] : null;
}

function rf_import_raw_option_issues( $id, $language ) {
    global $wpdb;
    $actual_language = $wpdb->get_var( $wpdb->prepare( "SELECT language_code FROM {$wpdb->prefix}icl_translations WHERE element_type='post_product' AND element_id=%d", $id ) );
    if ( $actual_language !== $language ) { return array( array( 'kind' => 'product_language', 'id' => $id ) ); }
    $issues = array(); $attached = array();
    $relations = $wpdb->get_results( $wpdb->prepare( "SELECT tt.taxonomy,t.term_id,t.name,tt.term_taxonomy_id,i.language_code AS lang FROM {$wpdb->term_relationships} r JOIN {$wpdb->term_taxonomy} tt USING(term_taxonomy_id) JOIN {$wpdb->terms} t USING(term_id) LEFT JOIN {$wpdb->prefix}icl_translations i ON i.element_id=tt.term_taxonomy_id AND i.element_type=CONCAT('tax_',tt.taxonomy) WHERE r.object_id=%d AND LEFT(tt.taxonomy,3)='pa_'", $id ), ARRAY_A );
    foreach ( $relations as $r ) {
        $attached[$r['term_taxonomy_id']] = true;
        if ( isset($r['name']) && !rf_import_label_matches_language($r['name'],$language) ) { $issues[] = array('kind'=>'parent_term_label','term_id'=>(int)$r['term_id']); }
        if ( $r['lang'] !== $language ) { $issues[] = array( 'kind' => 'parent_term_language', 'term_id' => (int) $r['term_id'] ); }
    }
    $values = $wpdb->get_results( $wpdb->prepare( "SELECT m.meta_id,m.meta_key,m.meta_value,v.ID AS variation_id FROM {$wpdb->posts} v JOIN {$wpdb->postmeta} m ON m.post_id=v.ID WHERE v.post_parent=%d AND v.post_type='product_variation' AND v.post_status NOT IN ('trash','auto-draft') AND LEFT(m.meta_key,13)='attribute_pa_' AND m.meta_value<>''", $id ), ARRAY_A );
    // Значения по умолчанию тоже участвуют в выборе варианта.
    $serialized = $wpdb->get_var( $wpdb->prepare( "SELECT meta_value FROM {$wpdb->postmeta} WHERE post_id=%d AND meta_key='_default_attributes' LIMIT 1", $id ) );
    $defaults = maybe_unserialize( $serialized );
    foreach ( is_array( $defaults ) ? $defaults : array() as $tax => $slug ) {
        if ( str_starts_with( $tax, 'pa_' ) && $slug !== '' ) { $values[] = array( 'meta_key' => 'attribute_' . $tax, 'meta_value' => $slug, 'variation_id' => 0 ); }
    }
    foreach ( $values as $v ) {
        $term = rf_import_raw_term( substr( $v['meta_key'], 10 ), 'slug', $v['meta_value'] );
        if ( $term && isset($term['name']) && !rf_import_label_matches_language($term['name'],$language) ) { $issues[] = array('kind'=>'variation_term_label','variation_id'=>(int)$v['variation_id'],'key'=>$v['meta_key']); }
        if ( ! $term || $term['lang'] !== $language || ! isset( $attached[$term['term_taxonomy_id']] ) ) {
            $issues[] = array( 'kind' => 'variation_or_default_term', 'variation_id' => (int) $v['variation_id'], 'key' => $v['meta_key'], 'value' => $v['meta_value'] );
        }
    }
    return $issues;
}

function rf_import_native_defaults( $id, $language, $allowed ) {
    global $wpdb;
    $raw = $wpdb->get_var( $wpdb->prepare( "SELECT meta_value FROM {$wpdb->postmeta} WHERE post_id=%d AND meta_key='_default_attributes' LIMIT 1", $id ) );
    $defaults = maybe_unserialize( $raw );
    if ( ! is_array( $defaults ) ) { return array(); }
    foreach ( $defaults as $tax => $slug ) {
        if ( ! str_starts_with( $tax, 'pa_' ) || $slug === '' ) { continue; }
        $source = rf_import_raw_term( $tax, 'slug', $slug ); $matches = array();
        $aid = wc_attribute_taxonomy_id_by_name( $tax );
        foreach ( array_keys( $allowed[$aid] ?? array() ) as $tid ) {
            $target = rf_import_raw_term( $tax, 'term_id', $tid );
            if ( $source && $target && $target['lang'] === $language && $source['trid'] && $source['trid'] === $target['trid'] ) { $matches[] = $target['slug']; }
        }
        if ( count( $matches ) !== 1 ) { return new WP_Error( 'rf_default_option', 'Не найден однозначный перевод значения по умолчанию', array( 'status' => 409 ) ); }
        $defaults[$tax] = $matches[0];
    }
    return $defaults;
}

// Меняется только порядок и позиции; значения, флаги и названия сохраняются.
function rf_import_distance_last_parent_attributes( $attributes ) {
    if ( ! is_array( $attributes ) || ! isset( $attributes['pa_distance'] ) ) { return $attributes; }
    $distance = $attributes['pa_distance'];
    unset( $attributes['pa_distance'] );
    $attributes['pa_distance'] = $distance;
    $position = 0;
    foreach ( $attributes as &$attribute ) { $attribute['position'] = $position++; }
    unset( $attribute );
    return $attributes;
}

// Проверяем смысл известных общих подписей, а не только языковую метку WPML.
function rf_import_label_matches_language( $name, $language, $english = null ) {
    $normalize = static function($value) { $value=trim(preg_replace('/\\s+/u',' ',(string)$value));return function_exists('mb_strtolower')?mb_strtolower($value,'UTF-8'):strtolower($value); };
    $groups = array(
        array('en'=>array('Walking','Walk'),'pt'=>array('Caminhada'),'es'=>array('Senderismo','Caminata')),
        array('en'=>array('Road running'),'pt'=>array('Corrida de estrada'),'es'=>array('Carrera en carretera','Carrera de carretera','Carrera en ruta')),
        array('en'=>array('Trail Run','Trail running'),'pt'=>array('Corrida de montanha','Trail Run','Trail running'),'es'=>array('Carrera de montaña','Trail Run','Trail running'))
    );
    foreach($groups as $group){$all=array_merge(...array_values($group));$needle=$normalize($english??$name);if(!in_array($needle,array_map($normalize,$all),true))continue;return isset($group[$language])&&in_array($normalize($name),array_map($normalize,$group[$language]),true);}
    return $english !== null ? rf_import_label_matches_language($name,$language) : true;
}

// WPML не должен создавать одноимённый перевод вместо уже существующего.
function rf_import_preserve_term_groups_on_save($post_id,$terms,$tt_ids,$taxonomy,$append,$old_tt_ids) {
    $callback=array('WPML_Terms_Translations','set_object_terms_action');
    $mapping_key=(int)$post_id.'|'.$taxonomy;
    if(!empty($GLOBALS['rf_term_save_mapping'][$mapping_key]))return;
    if(!str_starts_with($taxonomy,'pa_') || get_post_type($post_id)!=='product'){
        return call_user_func_array($callback,func_get_args());
    }
    $lang=apply_filters('wpml_element_language_code',null,array('element_id'=>(int)$post_id,'element_type'=>'post_product'));
    if(!$lang)return call_user_func_array($callback,func_get_args());
    global $wpdb;$mapped=array();$changed=false;
    if($append){$tt_ids=$wpdb->get_col($wpdb->prepare("SELECT r.term_taxonomy_id FROM {$wpdb->term_relationships} r JOIN {$wpdb->term_taxonomy} tt USING(term_taxonomy_id) WHERE r.object_id=%d AND tt.taxonomy=%s",(int)$post_id,$taxonomy));}
    foreach($tt_ids as $ttid){
        $source=$wpdb->get_row($wpdb->prepare("SELECT tt.term_id,i.language_code AS lang,i.trid FROM {$wpdb->term_taxonomy} tt LEFT JOIN {$wpdb->prefix}icl_translations i ON i.element_id=tt.term_taxonomy_id AND i.element_type=CONCAT('tax_',tt.taxonomy) WHERE tt.term_taxonomy_id=%d AND tt.taxonomy=%s",(int)$ttid,$taxonomy),ARRAY_A);
        if(!$source || !$source['trid']){
            rf_term_audit_write('term_save_unresolved',array('product_id'=>(int)$post_id,'taxonomy'=>$taxonomy,'ttid'=>(int)$ttid));return;
        }
        if($source['lang']===$lang){$mapped[]=(int)$source['term_id'];continue;}
        $ids=$wpdb->get_col($wpdb->prepare("SELECT tt.term_id FROM {$wpdb->term_taxonomy} tt JOIN {$wpdb->prefix}icl_translations i ON i.element_id=tt.term_taxonomy_id AND i.element_type=CONCAT('tax_',tt.taxonomy) WHERE tt.taxonomy=%s AND i.trid=%d AND i.language_code=%s",$taxonomy,(int)$source['trid'],$lang));
        if(count($ids)!==1){rf_term_audit_write('term_save_unresolved',array('product_id'=>(int)$post_id,'taxonomy'=>$taxonomy,'trid'=>(int)$source['trid'],'language'=>$lang));return;}
        $mapped[]=(int)$ids[0];$changed=true;
    }
    if(!$changed)return call_user_func_array($callback,func_get_args());
    // Повторный штатный вызов уже с терминами языка карточки: рекурсия завершается.
    $previous=apply_filters('wpml_current_language',null);
    try{
        do_action('wpml_switch_language',$lang);
        $GLOBALS['rf_term_save_mapping'][$mapping_key]=true;
        $saved=wp_set_object_terms((int)$post_id,array_values(array_unique($mapped)),$taxonomy,true);
        if(!is_wp_error($saved)){
            // wp_remove_object_terms повторно переводит ID и может удалить нужный перевод.
            // Удаляем только лишние сырые связи текущей карточки, не меняя общий словарь.
            $keep=implode(',',array_map('intval',$mapped));
            $wpdb->query($wpdb->prepare("DELETE r FROM {$wpdb->term_relationships} r JOIN {$wpdb->term_taxonomy} tt USING(term_taxonomy_id) WHERE r.object_id=%d AND tt.taxonomy=%s AND tt.term_id NOT IN ($keep)",(int)$post_id,$taxonomy));
            wp_cache_delete((int)$post_id,$taxonomy.'_relationships');
            wp_update_term_count(array_merge(array_map('intval',$tt_ids),array_map('intval',$saved)),$taxonomy);
        }
    }finally{unset($GLOBALS['rf_term_save_mapping'][$mapping_key]);do_action('wpml_switch_language',$previous);}
    rf_term_audit_write('term_save_mapped_existing',array('product_id'=>(int)$post_id,'taxonomy'=>$taxonomy,'language'=>$lang,'before_ttids'=>array_map('intval',$tt_ids),'after_term_ids'=>$mapped,'success'=>!is_wp_error($saved)));
}
add_action('wp_loaded',function(){
    $callback=array('WPML_Terms_Translations','set_object_terms_action');
    $priority=has_action('set_object_terms',$callback);
    if($priority!==false){remove_action('set_object_terms',$callback,$priority);add_action('set_object_terms','rf_import_preserve_term_groups_on_save',$priority,6);}
},100);
